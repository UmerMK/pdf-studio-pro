"""
PDF Studio Pro - Advanced PDF Editing Engine
Uses PyMuPDF (MuPDF C engine) for true content-stream editing:
  - Transparent text removal (fill=None, preserving background logos & vector graphics)
  - Smart font inspection, subset detection, Windows system font matching & custom font upload
  - Automatic QR code detection, color sampling (old color extraction), replacement & recoloring
  - Snapshot-based Undo / Redo history
"""

from __future__ import annotations

import base64
import io
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import pymupdf as fitz  # PyMuPDF (MuPDF C engine)
import numpy as np
import qrcode
from PIL import Image


# Base-14 PDF font fallback mapping
BASE14_MAP: Dict[str, str] = {
    "helv": "Helvetica",
    "hebo": "Helvetica-Bold",
    "heit": "Helvetica-Oblique",
    "hebi": "Helvetica-BoldOblique",
    "tiro": "Times-Roman",
    "tibo": "Times-Bold",
    "tiit": "Times-Italic",
    "tibi": "Times-BoldItalic",
    "cour": "Courier",
    "cobo": "Courier-Bold",
    "coit": "Courier-Oblique",
    "cobi": "Courier-BoldOblique",
}

WINDOWS_FONTS_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"

# Friendly names for common Windows font files
FONT_SEARCH_ALIASES: List[Tuple[List[str], List[str]]] = [
    (["times", "tnr", "serif"], ["times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"]),
    (["arial", "helvetica", "sans"], ["arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"]),
    (["calibri"], ["calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"]),
    (["segoe"], ["segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"]),
    (["georgia"], ["georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"]),
    (["verdana"], ["verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"]),
    (["tahoma"], ["tahoma.ttf", "tahomabd.ttf"]),
    (["courier", "consolas", "mono"], ["consola.ttf", "cour.ttf", "courbd.ttf"]),
    (["cambria"], ["cambria.ttc", "cambriab.ttf"]),
    (["garamond"], ["gara.ttf", "garabd.ttf", "garait.ttf"]),
    (["palatino", "pala"], ["pala.ttf", "palab.ttf", "palai.ttf"]),
    (["trebuchet", "trebuc"], ["trebuc.ttf", "trebucbd.ttf"]),
    (["comic"], ["comic.ttf", "comicbd.ttf"]),
    (["impact"], ["impact.ttf"]),
    (["century", "gothic"], ["gothic.ttf", "gothicb.ttf"]),
]


def clean_font_name(raw_name: str) -> Tuple[str, bool]:
    """Strip PDF subset prefix like 'ABCDEF+TimesNewRomanPSMT'."""
    if not raw_name:
        return "Unknown", False
    if "+" in raw_name and len(raw_name.split("+", 1)[0]) == 6:
        return raw_name.split("+", 1)[1], True
    return raw_name, False


def int_color_to_hex(color_int: int) -> str:
    """Convert PyMuPDF integer RGB color to #RRGGBB hex string."""
    r = (color_int >> 16) & 255
    g = (color_int >> 8) & 255
    b = color_int & 255
    return f"#{r:02x}{g:02x}{b:02x}"


def hex_to_rgb_float(hex_color: str) -> Tuple[float, float, float]:
    """Convert #RRGGBB hex to (r, g, b) floats in [0.0, 1.0]."""
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (0.0, 0.0, 0.0)
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


def hex_to_rgb_int(hex_color: str) -> Tuple[int, int, int]:
    """Convert #RRGGBB hex to (r, g, b) ints in [0, 255]."""
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (0, 0, 0)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def rgb_int_to_hex(rgb: Tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def detect_style_flags(font_name: str, flags: int = 0) -> Dict[str, bool]:
    low = font_name.lower()
    is_bold = bool(flags & 16) or any(k in low for k in ["bold", "bd", "black", "heavy", "semibold", "demi"])
    is_italic = bool(flags & 2) or any(k in low for k in ["italic", "oblique", "slant", "it"])
    is_mono = bool(flags & 8) or any(k in low for k in ["mono", "courier", "consolas", "code", "fixed"])
    is_serif = bool(flags & 4) or any(
        k in low for k in ["times", "serif", "georgia", "garamond", "cambria", "palatino", "book", "roman"]
    )
    return {
        "bold": is_bold,
        "italic": is_italic,
        "mono": is_mono,
        "serif": is_serif,
    }


def scan_system_fonts() -> List[Dict[str, str]]:
    """Scan Windows Fonts directory and return clean selectable TTF/OTF fonts."""
    fonts: List[Dict[str, str]] = []
    seen = set()

    # Add reliable built-in Base-14 PDF fonts first
    for code, display in [
        ("helv", "Helvetica (Built-in PDF)"),
        ("hebo", "Helvetica Bold (Built-in PDF)"),
        ("heit", "Helvetica Italic (Built-in PDF)"),
        ("hebi", "Helvetica Bold Italic (Built-in PDF)"),
        ("tiro", "Times Roman (Built-in PDF)"),
        ("tibo", "Times Bold (Built-in PDF)"),
        ("tiit", "Times Italic (Built-in PDF)"),
        ("tibi", "Times Bold Italic (Built-in PDF)"),
        ("cour", "Courier Mono (Built-in PDF)"),
        ("cobo", "Courier Bold (Built-in PDF)"),
    ]:
        fonts.append({"id": f"base14:{code}", "name": display, "path": "", "source": "base14"})

    if not WINDOWS_FONTS_DIR.exists():
        return fonts

    for entry in sorted(WINDOWS_FONTS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if entry.suffix.lower() not in {".ttf", ".otf"}:
            continue
        stem = entry.stem
        key = stem.lower()
        if key in seen:
            continue
        seen.add(key)

        # Make a prettier label from filename
        pretty = stem.replace("_", " ").replace("-", " ")
        # Try reading real family name from PyMuPDF safely
        try:
            f = fitz.Font(fontfile=str(entry))
            if f.name:
                pretty = f.name
        except Exception:
            pass

        fonts.append(
            {
                "id": f"sys:{entry.name}",
                "name": pretty,
                "path": str(entry),
                "source": "system",
            }
        )

    return fonts


@dataclass
class PDFSession:
    session_id: str
    filename: str
    doc_bytes: bytes
    history: List[bytes] = field(default_factory=list)
    history_index: int = -1
    custom_fonts: Dict[str, Dict[str, str]] = field(default_factory=dict)  # id -> {name, path}
    extracted_fonts_dir: Optional[Path] = None

    def push_state(self, new_bytes: bytes) -> None:
        # Truncate redo branch
        if self.history_index < len(self.history) - 1:
            self.history = self.history[: self.history_index + 1]
        self.history.append(new_bytes)
        # Keep max 30 snapshots to stay memory-light
        if len(self.history) > 30:
            self.history.pop(0)
        else:
            self.history_index += 1
        self.doc_bytes = new_bytes

    def undo(self) -> bool:
        if self.history_index > 0:
            self.history_index -= 1
            self.doc_bytes = self.history[self.history_index]
            return True
        return False

    def redo(self) -> bool:
        if self.history_index < len(self.history) - 1:
            self.history_index += 1
            self.doc_bytes = self.history[self.history_index]
            return True
        return False


class PDFEngine:
    def __init__(self, temp_dir: Path):
        self.temp_dir = temp_dir
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.sessions: Dict[str, PDFSession] = {}
        self.system_fonts = scan_system_fonts()
        self.system_font_map = {f["id"]: f for f in self.system_fonts}
        self.font_by_filename = {
            Path(f["path"]).name.lower(): f for f in self.system_fonts if f["path"]
        }

    def create_session(self, filename: str, pdf_bytes: bytes) -> PDFSession:
        # Validate PDF opens cleanly
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        doc.close()

        sid = str(uuid.uuid4())[:12]
        extracted_dir = self.temp_dir / sid / "fonts"
        extracted_dir.mkdir(parents=True, exist_ok=True)

        session = PDFSession(
            session_id=sid,
            filename=filename,
            doc_bytes=pdf_bytes,
            history=[pdf_bytes],
            history_index=0,
            extracted_fonts_dir=extracted_dir,
        )
        self.sessions[sid] = session
        return session

    def get_session(self, sid: str) -> PDFSession:
        if sid not in self.sessions:
            raise KeyError("Session not found")
        return self.sessions[sid]

    def match_best_font(self, raw_font_name: str, flags: int = 0, session: Optional[PDFSession] = None) -> Dict[str, Any]:
        """Find the closest matching system or Base-14 font for any PDF font name."""
        clean, is_subset = clean_font_name(raw_font_name)
        style = detect_style_flags(clean, flags)
        low = clean.lower()

        # 1. Exact/substring match in custom uploaded fonts
        if session:
            for fid, finfo in session.custom_fonts.items():
                if low in finfo["name"].lower() or finfo["name"].lower() in low:
                    return {"id": fid, "name": finfo["name"], "confidence": "exact_custom", "is_subset": is_subset}

        # 2. Match against known Windows font alias families
        for keywords, candidates in FONT_SEARCH_ALIASES:
            if any(k in low for k in keywords):
                # Pick best variant matching bold/italic
                target_idx = 0
                if style["bold"] and style["italic"] and len(candidates) >= 4:
                    target_idx = 3
                elif style["italic"] and len(candidates) >= 3:
                    target_idx = 2
                elif style["bold"] and len(candidates) >= 2:
                    target_idx = 1

                for idx in [target_idx, 0] + list(range(len(candidates))):
                    fname = candidates[idx].lower()
                    if fname in self.font_by_filename:
                        f = self.font_by_filename[fname]
                        return {
                            "id": f["id"],
                            "name": f["name"],
                            "confidence": "family_match",
                            "is_subset": is_subset,
                        }

        # 3. Direct fuzzy match against installed system font display names
        tokens = [t for t in re.split(r"[^a-z0-9]+", low) if len(t) >= 3]
        for f in self.system_fonts:
            if f["source"] != "system":
                continue
            fl = f["name"].lower()
            if tokens and tokens[0] in fl:
                return {"id": f["id"], "name": f["name"], "confidence": "fuzzy_match", "is_subset": is_subset}

        # 4. Graceful style-aware fallback (Serif / Mono / Sans)
        if style["mono"]:
            code = "cobo" if style["bold"] else "cour"
        elif style["serif"]:
            if style["bold"] and style["italic"]:
                code = "tibi"
            elif style["bold"]:
                code = "tibo"
            elif style["italic"]:
                code = "tiit"
            else:
                code = "tiro"
        else:
            if style["bold"] and style["italic"]:
                code = "hebi"
            elif style["bold"]:
                code = "hebo"
            elif style["italic"]:
                code = "heit"
            else:
                code = "helv"

        return {
            "id": f"base14:{code}",
            "name": BASE14_MAP[code],
            "confidence": "fallback",
            "is_subset": is_subset,
        }

    def resolve_font_for_insert(self, font_id: str, session: PDFSession) -> Tuple[str, Optional[str]]:
        """Return (fontname_for_pymupdf, fontfile_path_or_none)."""
        if not font_id:
            return ("helv", None)
        if font_id.startswith("base14:"):
            code = font_id.split(":", 1)[1]
            return (code if code in BASE14_MAP else "helv", None)
        if font_id.startswith("custom:") and font_id in session.custom_fonts:
            info = session.custom_fonts[font_id]
            safe_name = re.sub(r"[^A-Za-z0-9]", "", info["name"])[:20] or "CustomFont"
            return (f"F_{safe_name}", info["path"])
        if font_id in self.system_font_map:
            info = self.system_font_map[font_id]
            if info["path"] and Path(info["path"]).exists():
                safe_name = re.sub(r"[^A-Za-z0-9]", "", Path(info["path"]).stem)[:20] or "SysFont"
                return (f"F_{safe_name}", info["path"])
        return ("helv", None)

    def get_document_info(self, sid: str) -> Dict[str, Any]:
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            pages = []
            for i, page in enumerate(doc):
                rect = page.rect
                pages.append(
                    {
                        "index": i,
                        "width": round(rect.width, 2),
                        "height": round(rect.height, 2),
                    }
                )
            return {
                "session_id": sid,
                "filename": session.filename,
                "page_count": len(doc),
                "pages": pages,
                "can_undo": session.history_index > 0,
                "can_redo": session.history_index < len(session.history) - 1,
                "history_pos": session.history_index + 1,
                "history_len": len(session.history),
            }
        finally:
            doc.close()

    def render_page_png(self, sid: str, page_index: int, zoom: float = 1.5) -> Tuple[bytes, float, float]:
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            mat = fitz.Matrix(zoom, zoom)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            return pix.tobytes("png"), page.rect.width, page.rect.height
        finally:
            doc.close()

    def get_page_spans_and_fonts(self, sid: str, page_index: int) -> Dict[str, Any]:
        """Extract every text span (for click-to-edit) and full font inventory for the page."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            text_dict = page.get_text("dict")
            spans_out: List[Dict[str, Any]] = []
            font_usage: Dict[str, Dict[str, Any]] = {}

            # Inspect embedded fonts metadata from PDF objects
            embedded_info: Dict[str, Dict[str, Any]] = {}
            for font_tuple in page.get_fonts(full=True):
                xref, ext, ftype, basefont, name, encoding = font_tuple[:6]
                clean, is_sub = clean_font_name(basefont)
                embedded_info[basefont] = {
                    "xref": xref,
                    "ext": ext,
                    "type": ftype,
                    "basefont": basefont,
                    "clean_name": clean,
                    "is_subset": is_sub,
                    "is_embedded": bool(xref and ext and ext != "n/a"),
                    "encoding": encoding,
                }
                embedded_info[clean] = embedded_info[basefont]

            span_id = 0
            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = sp.get("text", "")
                        if not txt or not txt.strip():
                            continue
                        raw_font = sp.get("font", "")
                        clean_name, is_sub = clean_font_name(raw_font)
                        size = round(float(sp.get("size", 12.0)), 2)
                        flags = int(sp.get("flags", 0))
                        color_hex = int_color_to_hex(int(sp.get("color", 0)))
                        bbox = [round(float(v), 2) for v in sp.get("bbox", [0, 0, 0, 0])]
                        origin = [round(float(v), 2) for v in sp.get("origin", [bbox[0], bbox[3]])]
                        match = self.match_best_font(raw_font, flags, session)
                        meta = embedded_info.get(raw_font) or embedded_info.get(clean_name) or {}

                        spans_out.append(
                            {
                                "id": span_id,
                                "text": txt,
                                "bbox": bbox,
                                "origin": origin,
                                "font": raw_font,
                                "clean_font": clean_name,
                                "size": size,
                                "color": color_hex,
                                "flags": flags,
                                "is_subset": is_sub or meta.get("is_subset", False),
                                "is_embedded": meta.get("is_embedded", False),
                                "font_type": meta.get("type", "Unknown"),
                                "suggested_font_id": match["id"],
                                "suggested_font_name": match["name"],
                                "match_confidence": match["confidence"],
                            }
                        )
                        span_id += 1

                        if clean_name not in font_usage:
                            font_usage[clean_name] = {
                                "raw_font": raw_font,
                                "clean_name": clean_name,
                                "count": 0,
                                "sample": txt[:40],
                                "is_subset": is_sub or meta.get("is_subset", False),
                                "is_embedded": meta.get("is_embedded", False),
                                "font_type": meta.get("type", "Unknown"),
                                "ext": meta.get("ext", "n/a"),
                                "suggested_font_id": match["id"],
                                "suggested_font_name": match["name"],
                                "match_confidence": match["confidence"],
                            }
                        font_usage[clean_name]["count"] += 1

            return {
                "page_index": page_index,
                "width": round(page.rect.width, 2),
                "height": round(page.rect.height, 2),
                "spans": spans_out,
                "fonts": sorted(font_usage.values(), key=lambda x: -x["count"]),
            }
        finally:
            doc.close()

    def edit_text_transparent(
        self,
        sid: str,
        page_index: int,
        bbox: List[float],
        origin: List[float],
        new_text: str,
        font_id: str,
        font_size: float,
        color_hex: str,
        remove_mode: str = "transparent",
        bg_fill_hex: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        TRUE content-stream transparent text edit!
        Removes ONLY the old text operators inside `bbox` with fill=None,
        leaving background logos, watermarks, gradients, and vector graphics 100% untouched.
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            # Slight shrink on Y so we don't accidentally hit neighboring line glyphs
            x0, y0, x1, y1 = [float(v) for v in bbox]
            redact_rect = fitz.Rect(x0 - 0.5, y0 + 0.5, x1 + 0.5, y1 - 0.5)
            if redact_rect.height <= 0 or redact_rect.width <= 0:
                redact_rect = fitz.Rect(x0, y0, x1, y1)

            if remove_mode == "solid" and bg_fill_hex:
                fill_rgb = hex_to_rgb_float(bg_fill_hex)
                page.add_redact_annot(redact_rect, fill=fill_rgb)
            else:
                # THE MAGIC: fill=None keeps background logos & transparency intact!
                page.add_redact_annot(redact_rect, fill=None)

            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,       # Preserve background images & logos!
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,  # Preserve vector graphics & lines!
                text=fitz.PDF_REDACT_TEXT_REMOVE,        # Remove ONLY the text operators!
            )

            if new_text != "":
                fontname, fontfile = self.resolve_font_for_insert(font_id, session)
                rgb = hex_to_rgb_float(color_hex)
                pt = fitz.Point(float(origin[0]), float(origin[1]))
                if fontfile:
                    page.insert_text(
                        pt,
                        new_text,
                        fontsize=float(font_size),
                        fontname=fontname,
                        fontfile=fontfile,
                        color=rgb,
                        overlay=True,
                    )
                else:
                    page.insert_text(
                        pt,
                        new_text,
                        fontsize=float(font_size),
                        fontname=fontname,
                        color=rgb,
                        overlay=True,
                    )

            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def replace_font_on_page(
        self,
        sid: str,
        page_index: int,
        target_clean_font: str,
        replacement_font_id: str,
    ) -> Dict[str, Any]:
        """Replace every occurrence of a font on the page transparently (no white boxes!)."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            text_dict = page.get_text("dict")
            to_replace = []

            for block in text_dict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = sp.get("text", "")
                        if not txt or not txt.strip():
                            continue
                        clean, _ = clean_font_name(sp.get("font", ""))
                        if clean == target_clean_font:
                            to_replace.append(sp)

            if not to_replace:
                return {"replaced": 0, "info": self.get_document_info(sid)}

            for sp in to_replace:
                x0, y0, x1, y1 = sp["bbox"]
                redact_rect = fitz.Rect(x0 - 0.3, y0 + 0.5, x1 + 0.3, y1 - 0.5)
                page.add_redact_annot(redact_rect, fill=None)

            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                text=fitz.PDF_REDACT_TEXT_REMOVE,
            )

            fontname, fontfile = self.resolve_font_for_insert(replacement_font_id, session)
            for sp in to_replace:
                rgb = hex_to_rgb_float(int_color_to_hex(int(sp.get("color", 0))))
                pt = fitz.Point(float(sp["origin"][0]), float(sp["origin"][1]))
                kwargs = dict(
                    fontsize=float(sp.get("size", 12)),
                    fontname=fontname,
                    color=rgb,
                    overlay=True,
                )
                if fontfile:
                    kwargs["fontfile"] = fontfile
                page.insert_text(pt, sp["text"], **kwargs)

            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return {"replaced": len(to_replace), "info": self.get_document_info(sid)}
        finally:
            doc.close()

    def add_text(
        self,
        sid: str,
        page_index: int,
        x: float,
        y: float,
        text: str,
        font_id: str,
        font_size: float,
        color_hex: str,
    ) -> Dict[str, Any]:
        """Insert new transparent-background text anywhere on the page."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            fontname, fontfile = self.resolve_font_for_insert(font_id, session)
            rgb = hex_to_rgb_float(color_hex)
            pt = fitz.Point(float(x), float(y))
            kwargs = dict(
                fontsize=float(font_size),
                fontname=fontname,
                color=rgb,
                overlay=True,
            )
            if fontfile:
                kwargs["fontfile"] = fontfile
            page.insert_text(pt, text, **kwargs)

            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def detect_qr_codes(self, sid: str, page_index: int) -> List[Dict[str, Any]]:
        """
        Render the page at high DPI, detect all QR codes with OpenCV,
        decode their content, AND automatically sample their old foreground/background colors!
        """
        scale = 2.5
        png_bytes, pw, ph = self.render_page_png(sid, page_index, zoom=scale)
        arr = np.frombuffer(png_bytes, dtype=np.uint8)
        img_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img_bgr is None:
            return []

        detector = cv2.QRCodeDetector()
        results: List[Dict[str, Any]] = []

        found = False
        try:
            retval, decoded_info, points, _ = detector.detectAndDecodeMulti(img_bgr)
            if retval and points is not None:
                found = True
                for idx, pts in enumerate(points):
                    text = decoded_info[idx] if idx < len(decoded_info) else ""
                    xs = pts[:, 0]
                    ys = pts[:, 1]
                    x0, y0, x1, y1 = float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())
                    fg_hex, bg_hex = self._sample_qr_colors(img_bgr, x0, y0, x1, y1)
                    results.append(
                        {
                            "id": idx,
                            "data": text or "(Unreadable QR)",
                            "bbox": [
                                round(x0 / scale, 2),
                                round(y0 / scale, 2),
                                round(x1 / scale, 2),
                                round(y1 / scale, 2),
                            ],
                            "fg_color": fg_hex,
                            "bg_color": bg_hex,
                        }
                    )
        except Exception:
            pass

        if not found:
            text, pts, _ = detector.detectAndDecode(img_bgr)
            if pts is not None and len(pts) > 0:
                p = pts.reshape(-1, 2)
                x0, y0, x1, y1 = float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max())
                fg_hex, bg_hex = self._sample_qr_colors(img_bgr, x0, y0, x1, y1)
                results.append(
                    {
                        "id": 0,
                        "data": text or "(Unreadable QR)",
                        "bbox": [
                            round(x0 / scale, 2),
                            round(y0 / scale, 2),
                            round(x1 / scale, 2),
                            round(y1 / scale, 2),
                        ],
                        "fg_color": fg_hex,
                        "bg_color": bg_hex,
                    }
                )

        return results

    def _sample_qr_colors(
        self, img_bgr: np.ndarray, x0: float, y0: float, x1: float, y1: float
    ) -> Tuple[str, str]:
        """Extract dominant dark (foreground/old color) and light (background) colors of a QR code."""
        h, w = img_bgr.shape[:2]
        crop = img_bgr[max(0, int(y0)) : min(h, int(y1)), max(0, int(x0)) : min(w, int(x1))]
        if crop.size == 0:
            return ("#000000", "#ffffff")

        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB).reshape(-1, 3)
        # Luminance per pixel
        lum = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
        p20 = np.percentile(lum, 20)
        p80 = np.percentile(lum, 80)

        dark_pixels = rgb[lum <= max(p20, 1)]
        light_pixels = rgb[lum >= min(p80, 254)]

        if len(dark_pixels) > 0:
            fg = tuple(int(v) for v in np.median(dark_pixels, axis=0))
        else:
            fg = (0, 0, 0)

        if len(light_pixels) > 0:
            bg = tuple(int(v) for v in np.median(light_pixels, axis=0))
        else:
            bg = (255, 255, 255)

        return rgb_int_to_hex(fg), rgb_int_to_hex(bg)

    def generate_qr_png(
        self,
        data: str,
        fg_color: str = "#000000",
        bg_color: str = "#ffffff",
        transparent_bg: bool = False,
        border: int = 1,
        ec_level: str = "M",
        size_px: int = 600,
    ) -> bytes:
        ec_map = {
            "L": qrcode.constants.ERROR_CORRECT_L,
            "M": qrcode.constants.ERROR_CORRECT_M,
            "Q": qrcode.constants.ERROR_CORRECT_Q,
            "H": qrcode.constants.ERROR_CORRECT_H,
        }
        qr = qrcode.QRCode(
            version=None,
            error_correction=ec_map.get(ec_level.upper(), qrcode.constants.ERROR_CORRECT_M),
            box_size=12,
            border=max(0, int(border)),
        )
        qr.add_data(data)
        qr.make(fit=True)

        fg_rgb = hex_to_rgb_int(fg_color)
        bg_rgb = hex_to_rgb_int(bg_color)

        img = qr.make_image(fill_color=fg_rgb, back_color=bg_rgb).convert("RGBA")

        if transparent_bg:
            pixels = img.getdata()
            new_pixels = []
            for r, g, b, a in pixels:
                # Make exact background pixels transparent
                if abs(r - bg_rgb[0]) <= 8 and abs(g - bg_rgb[1]) <= 8 and abs(b - bg_rgb[2]) <= 8:
                    new_pixels.append((bg_rgb[0], bg_rgb[1], bg_rgb[2], 0))
                else:
                    new_pixels.append((r, g, b, 255))
            img.putdata(new_pixels)

        img = img.resize((size_px, size_px), Image.Resampling.NEAREST)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def place_or_replace_qr(
        self,
        sid: str,
        page_index: int,
        data: str,
        bbox: List[float],
        fg_color: str = "#000000",
        bg_color: str = "#ffffff",
        transparent_bg: bool = True,
        replace_existing: bool = False,
        ec_level: str = "M",
        border: int = 0,
    ) -> Dict[str, Any]:
        """
        Insert a new QR code or FULLY replace an existing QR code cleanly with ZERO leftover edge dots/lines!
        Strategy when replace_existing=True:
          1. Check if the bbox matches an embedded raster image xref on the page.
             If it does, swap it directly with page.replace_image(xref, stream=...) so z-order,
             rotation, and exact pixel boundaries are preserved 100% cleanly!
          2. Otherwise (vector/cropped QR), expand the bbox slightly and redact both vector
             graphics & raster images in that exact rect, then insert the crisp replacement QR.
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            x0, y0, x1, y1 = [float(v) for v in bbox]
            rect = fitz.Rect(x0, y0, x1, y1)

            qr_png = self.generate_qr_png(
                data=data,
                fg_color=fg_color,
                bg_color=bg_color,
                transparent_bg=transparent_bg,
                border=border,
                ec_level=ec_level,
                size_px=1000,
            )

            if replace_existing:
                matched_xref = self._find_overlapping_image_xref(page, rect, min_overlap_ratio=0.45)
                if matched_xref is not None:
                    # TRUE in-place image replacement — zero edge artifacts, exact original frame!
                    page.replace_image(matched_xref, stream=qr_png)
                else:
                    # Vector QR or flattened region: pad rect slightly to eliminate stray top/bottom dots
                    pad = 2.5
                    clean_rect = fitz.Rect(
                        max(page.rect.x0, x0 - pad),
                        max(page.rect.y0, y0 - pad),
                        min(page.rect.x1, x1 + pad),
                        min(page.rect.y1, y1 + pad),
                    )
                    fill = None if transparent_bg else hex_to_rgb_float(bg_color)
                    page.add_redact_annot(clean_rect, fill=fill)
                    page.apply_redactions(
                        images=fitz.PDF_REDACT_IMAGE_REMOVE,
                        graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                        text=fitz.PDF_REDACT_TEXT_NONE,
                    )
                    page.insert_image(rect, stream=qr_png, overlay=True, keep_proportion=False)
            else:
                page.insert_image(rect, stream=qr_png, overlay=True, keep_proportion=True)

            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def _find_overlapping_image_xref(
        self, page: fitz.Page, target_rect: fitz.Rect, min_overlap_ratio: float = 0.45
    ) -> Optional[int]:
        """Find the embedded image xref on the page whose bbox best matches target_rect."""
        best_xref = None
        best_score = 0.0
        target_area = max(target_rect.width * target_rect.height, 1.0)

        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref", 0)
            if not xref:
                continue
            ib = fitz.Rect(info["bbox"])
            inter = ib & target_rect
            if inter.is_empty:
                continue
            inter_area = inter.width * inter.height
            ib_area = max(ib.width * ib.height, 1.0)
            # IoU-like score so a full-page background image doesn't falsely match a small QR code
            iou = inter_area / (target_area + ib_area - inter_area)
            if iou >= min_overlap_ratio and iou > best_score:
                best_score = iou
                best_xref = xref
        return best_xref

    # -----------------------------------------------------------------------
    # Full Page Image Inspector & Editor
    # -----------------------------------------------------------------------

    def get_page_images(self, sid: str, page_index: int) -> List[Dict[str, Any]]:
        """Return every embedded image on the page with thumbnail, bbox, xref, and QR check."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            out: List[Dict[str, Any]] = []
            seen_keys = set()

            for idx, info in enumerate(page.get_image_info(xrefs=True)):
                xref = int(info.get("xref", 0))
                bbox = [round(float(v), 2) for v in info.get("bbox", [0, 0, 0, 0])]
                rect_w = bbox[2] - bbox[0]
                rect_h = bbox[3] - bbox[1]
                if rect_w < 4 or rect_h < 4:
                    continue

                key = (xref, round(bbox[0], 1), round(bbox[1], 1))
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                thumb_url = ""
                orig_w = int(info.get("width", 0))
                orig_h = int(info.get("height", 0))
                ext = "png"
                if xref > 0:
                    try:
                        img_dict = doc.extract_image(xref)
                        raw_bytes = img_dict["image"]
                        ext = img_dict.get("ext", "png")
                        pil_img = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
                        pil_img.thumbnail((140, 140), Image.Resampling.LANCZOS)
                        tbuf = io.BytesIO()
                        pil_img.save(tbuf, format="PNG")
                        thumb_url = "data:image/png;base64," + base64.b64encode(tbuf.getvalue()).decode("ascii")
                    except Exception:
                        pass

                out.append(
                    {
                        "id": idx,
                        "xref": xref,
                        "bbox": bbox,
                        "width_px": orig_w,
                        "height_px": orig_h,
                        "width_pt": round(rect_w, 1),
                        "height_pt": round(rect_h, 1),
                        "ext": ext,
                        "thumbnail": thumb_url,
                    }
                )
            return out
        finally:
            doc.close()

    def extract_image_bytes(self, sid: str, xref: int) -> Tuple[bytes, str]:
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            img_dict = doc.extract_image(xref)
            raw = img_dict["image"]
            ext = img_dict.get("ext", "png")
            return raw, ext
        finally:
            doc.close()

    def replace_page_image(
        self, sid: str, page_index: int, xref: int, new_img_bytes: bytes
    ) -> Dict[str, Any]:
        """Replace an embedded image in-place using MuPDF's native replace_image (keeps exact box/z-order!)."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            # Convert to PNG if needed so alpha transparency is cleanly preserved
            pil = Image.open(io.BytesIO(new_img_bytes))
            buf = io.BytesIO()
            pil.save(buf, format="PNG")
            page.replace_image(xref, stream=buf.getvalue())
            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def delete_page_image(
        self, sid: str, page_index: int, xref: int, bbox: Optional[List[float]] = None
    ) -> Dict[str, Any]:
        """Remove an embedded image from the page cleanly without touching text or other graphics."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            if bbox:
                page.add_redact_annot(fitz.Rect(*bbox), fill=None)
                page.apply_redactions(
                    images=fitz.PDF_REDACT_IMAGE_REMOVE,
                    graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                    text=fitz.PDF_REDACT_TEXT_NONE,
                )
            elif xref > 0:
                page.delete_image(xref)
            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def add_image(
        self,
        sid: str,
        page_index: int,
        bbox: List[float],
        img_bytes: bytes,
    ) -> Dict[str, Any]:
        """Insert an image/logo onto the PDF page preserving PNG alpha transparency."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            rect = fitz.Rect(*[float(v) for v in bbox])
            page.insert_image(rect, stream=img_bytes, overlay=True, keep_proportion=True)
            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    # -----------------------------------------------------------------------
    # Smart Object Decomposition (Raster + Vector Clusters + Sub-Objects!)
    # -----------------------------------------------------------------------

    def _classify_image_pil(
        self, pil_img: Image.Image, bbox_w: float, bbox_h: float, page_w: float, page_h: float
    ) -> str:
        """Smartly classify an image as Full-Page Image, QR Code, Logo / Icon, or Photo."""
        area_ratio = (bbox_w * bbox_h) / max(page_w * page_h, 1.0)
        if area_ratio > 0.68:
            return "Full-Page Image"
        aspect = bbox_w / max(bbox_h, 1.0)
        if 0.78 <= aspect <= 1.28:
            try:
                rgb = np.array(pil_img.convert("RGB"))
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                det = cv2.QRCodeDetector()
                _, pts, _ = det.detectAndDecode(bgr)
                if pts is not None and len(pts) > 0:
                    return "QR Code"
            except Exception:
                pass
        if pil_img.mode == "RGBA":
            alpha = np.array(pil_img.split()[-1])
            if np.mean(alpha < 245) > 0.08:
                return "Logo / Transparent"
        small = pil_img.convert("RGB").resize((64, 64))
        unique_colors = len(set(small.getdata()))
        if unique_colors < 220 and max(bbox_w, bbox_h) < page_w * 0.5:
            return "Logo / Graphic"
        return "Photo / Image"

    def _crop_page_thumb(
        self, page_bgr: np.ndarray, scale: float, bbox: List[float], max_dim: int = 128
    ) -> str:
        h, w = page_bgr.shape[:2]
        x0 = max(0, int(bbox[0] * scale))
        y0 = max(0, int(bbox[1] * scale))
        x1 = min(w, int(bbox[2] * scale))
        y1 = min(h, int(bbox[3] * scale))
        if x1 <= x0 + 2 or y1 <= y0 + 2:
            return ""
        crop = cv2.cvtColor(page_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB)
        pil = Image.fromarray(crop)
        pil.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        pil.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    def _cluster_vector_drawings(self, page: fitz.Page, gap_pt: float = 10.0) -> List[Dict[str, Any]]:
        """Group nearby vector drawing paths into distinct visual objects (emblems, icons, frames, vector QRs)."""
        rects: List[fitz.Rect] = []
        pw, ph = page.rect.width, page.rect.height
        page_area = pw * ph

        for d in page.get_drawings():
            r = d.get("rect")
            if not r:
                continue
            r = fitz.Rect(r) & page.rect
            if r.is_empty:
                continue
            if r.width < 3 and r.height < 3:
                continue
            if (r.width * r.height) > page_area * 0.88:
                continue
            rects.append(r)

        if not rects:
            return []

        merged: List[fitz.Rect] = []
        counts: List[int] = []
        for r in rects:
            expanded = fitz.Rect(r.x0 - gap_pt, r.y0 - gap_pt, r.x1 + gap_pt, r.y1 + gap_pt)
            hit = -1
            for i, mr in enumerate(merged):
                if not (mr & expanded).is_empty:
                    hit = i
                    break
            if hit >= 0:
                merged[hit] |= r
                counts[hit] += 1
            else:
                merged.append(fitz.Rect(r))
                counts.append(1)

        changed = True
        while changed and len(merged) > 1:
            changed = False
            i = 0
            while i < len(merged):
                j = i + 1
                while j < len(merged):
                    exp_i = fitz.Rect(
                        merged[i].x0 - gap_pt * 0.6,
                        merged[i].y0 - gap_pt * 0.6,
                        merged[i].x1 + gap_pt * 0.6,
                        merged[i].y1 + gap_pt * 0.6,
                    )
                    if not (exp_i & merged[j]).is_empty:
                        merged[i] |= merged[j]
                        counts[i] += counts[j]
                        merged.pop(j)
                        counts.pop(j)
                        changed = True
                    else:
                        j += 1
                i += 1

        out: List[Dict[str, Any]] = []
        for mr, cnt in zip(merged, counts):
            if mr.width < 18 or mr.height < 18:
                continue
            label = "Vector Graphic"
            if cnt >= 25 and 0.78 <= (mr.width / max(mr.height, 1.0)) <= 1.28:
                label = "Vector Shape / QR"
            elif cnt >= 6:
                label = "Vector Emblem / Diagram"
            elif mr.height < 35 and mr.width > 120:
                label = "Banner / Divider"
            out.append(
                {
                    "bbox": [round(mr.x0, 2), round(mr.y0, 2), round(mr.x1, 2), round(mr.y1, 2)],
                    "path_count": cnt,
                    "label": label,
                }
            )
        return sorted(out, key=lambda x: (x["bbox"][1], x["bbox"][0]))[:30]

    def _detect_sub_objects_in_page_image(
        self, page_bgr: np.ndarray, scale: float, parent_bbox: List[float]
    ) -> List[Dict[str, Any]]:
        """
        When a PDF has a large/flattened picture (like a scan or poster),
        use OpenCV contour & morphological grouping to detect every distinct visual
        object INSIDE that picture (logos, stamps, boxes, photos, QR blocks).
        """
        h, w = page_bgr.shape[:2]
        px0 = max(0, int(parent_bbox[0] * scale))
        py0 = max(0, int(parent_bbox[1] * scale))
        px1 = min(w, int(parent_bbox[2] * scale))
        py1 = min(h, int(parent_bbox[3] * scale))
        roi = page_bgr[py0:py1, px0:px1]
        if roi.size == 0 or roi.shape[0] < 60 or roi.shape[1] < 60:
            return []

        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 45, 130)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
        closed = cv2.dilate(edges, kernel, iterations=2)

        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        roi_area = float(roi.shape[0] * roi.shape[1])
        items: List[Dict[str, Any]] = []

        for c in contours:
            x, y, cw, ch = cv2.boundingRect(c)
            area = float(cw * ch)
            if area < roi_area * 0.008 or area > roi_area * 0.72:
                continue
            if cw < 32 or ch < 32:
                continue
            bx0 = (px0 + x) / scale
            by0 = (py0 + y) / scale
            bx1 = (px0 + x + cw) / scale
            by1 = (py0 + y + ch) / scale
            items.append(
                {
                    "bbox": [round(bx0, 2), round(by0, 2), round(bx1, 2), round(by1, 2)],
                    "area": area,
                }
            )

        items.sort(key=lambda d: -d["area"])
        return items[:16]

    def get_page_objects(self, sid: str, page_index: int) -> Dict[str, Any]:
        """
        Unified Smart Object Scanner:
          1. Embedded raster images (with smart classification: QR / Logo / Photo / Scan)
          2. Clustered vector graphics (emblems, icons, banners, vector QRs)
          3. Sub-objects detected inside large/flattened pictures
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            pw, ph = page.rect.width, page.rect.height
            scale = 1.6
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            page_bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), dtype=np.uint8), cv2.IMREAD_COLOR)

            objects: List[Dict[str, Any]] = []
            obj_id = 1
            seen_img_keys = set()
            large_images: List[List[float]] = []

            # Count how many instances share each underlying image xref (Image Asset vs Instance!)
            raw_img_infos = page.get_image_info(xrefs=True)
            xref_instance_counts: Dict[int, int] = {}
            for info in raw_img_infos:
                xr = int(info.get("xref", 0))
                if xr > 0:
                    xref_instance_counts[xr] = xref_instance_counts.get(xr, 0) + 1

            for info in raw_img_infos:
                xref = int(info.get("xref", 0))
                bbox = [round(float(v), 2) for v in info.get("bbox", [0, 0, 0, 0])]
                rw, rh = bbox[2] - bbox[0], bbox[3] - bbox[1]
                orig_w, orig_h = int(info.get("width", 0)), int(info.get("height", 0))
                # Filter out tiny 1x1 degenerate mask/spacer artifacts so Object Inspector stays clean
                if rw < 6 or rh < 6:
                    continue
                if orig_w > 0 and orig_h > 0 and orig_w <= 2 and orig_h <= 2:
                    continue
                key = (xref, round(bbox[0], 1), round(bbox[1], 1))
                if key in seen_img_keys:
                    continue
                seen_img_keys.add(key)

                thumb = ""
                label = "Photo / Image"
                ext = "png"

                if xref > 0:
                    try:
                        img_dict = doc.extract_image(xref)
                        raw = img_dict["image"]
                        ext = img_dict.get("ext", "png")
                        pil = Image.open(io.BytesIO(raw))
                        label = self._classify_image_pil(pil, rw, rh, pw, ph)
                        pil_thumb = pil.convert("RGBA")
                        pil_thumb.thumbnail((130, 130), Image.Resampling.LANCZOS)
                        tbuf = io.BytesIO()
                        pil_thumb.save(tbuf, format="PNG")
                        thumb = "data:image/png;base64," + base64.b64encode(tbuf.getvalue()).decode("ascii")
                    except Exception:
                        pass
                if not thumb and page_bgr is not None:
                    thumb = self._crop_page_thumb(page_bgr, scale, bbox)

                if (rw * rh) / max(pw * ph, 1.0) >= 0.35:
                    large_images.append(bbox)

                objects.append(
                    {
                        "id": f"img-{obj_id}",
                        "kind": "image",
                        "label": label,
                        "xref": xref,
                        "bbox": bbox,
                        "width_px": orig_w,
                        "height_px": orig_h,
                        "width_pt": round(rw, 1),
                        "height_pt": round(rh, 1),
                        "ext": ext,
                        "thumbnail": thumb,
                        "asset_occurrences": xref_instance_counts.get(xref, 1) if xref > 0 else 1,
                    }
                )
                obj_id += 1

            for vc in self._cluster_vector_drawings(page):
                bb = vc["bbox"]
                thumb = self._crop_page_thumb(page_bgr, scale, bb) if page_bgr is not None else ""
                objects.append(
                    {
                        "id": f"vec-{obj_id}",
                        "kind": "vector",
                        "label": vc["label"],
                        "xref": 0,
                        "path_count": vc["path_count"],
                        "bbox": bb,
                        "width_pt": round(bb[2] - bb[0], 1),
                        "height_pt": round(bb[3] - bb[1], 1),
                        "thumbnail": thumb,
                    }
                )
                obj_id += 1

            if page_bgr is not None:
                for pbbox in large_images:
                    for sub in self._detect_sub_objects_in_page_image(page_bgr, scale, pbbox):
                        bb = sub["bbox"]
                        thumb = self._crop_page_thumb(page_bgr, scale, bb)
                        objects.append(
                            {
                                "id": f"sub-{obj_id}",
                                "kind": "sub",
                                "label": "Object Inside Picture",
                                "xref": 0,
                                "bbox": bb,
                                "width_pt": round(bb[2] - bb[0], 1),
                                "height_pt": round(bb[3] - bb[1], 1),
                                "thumbnail": thumb,
                            }
                        )
                        obj_id += 1

            return {
                "page_index": page_index,
                "counts": {
                    "all": len(objects),
                    "image": sum(1 for o in objects if o["kind"] == "image"),
                    "vector": sum(1 for o in objects if o["kind"] == "vector"),
                    "sub": sum(1 for o in objects if o["kind"] == "sub"),
                },
                "objects": objects,
            }
        finally:
            doc.close()

    def remove_white_background_from_image(
        self, sid: str, page_index: int, xref: int, tolerance: int = 32
    ) -> Dict[str, Any]:
        """Make near-white background pixels transparent inside an embedded image (in-place!)."""
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            img_dict = doc.extract_image(xref)
            pil = Image.open(io.BytesIO(img_dict["image"])).convert("RGBA")
            arr = np.array(pil)
            r, g, b, a = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
            white_mask = (r >= 255 - tolerance) & (g >= 255 - tolerance) & (b >= 255 - tolerance)
            arr[:, :, 3] = np.where(white_mask, 0, a)
            out_pil = Image.fromarray(arr, mode="RGBA")
            buf = io.BytesIO()
            out_pil.save(buf, format="PNG")
            page.replace_image(xref, stream=buf.getvalue())
            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def smart_erase_region(
        self, sid: str, page_index: int, bbox: List[float], mode: str = "inpaint"
    ) -> Dict[str, Any]:
        """
        Smartly erase ANY region on the page:
          - 'transparent': Removes raster/vector/text operators inside bbox keeping background behind it.
          - 'inpaint': Renders the region with OpenCV Telea inpainting so stamps/logos/objects inside
            a flattened picture disappear seamlessly using the surrounding background texture & color!
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            x0, y0, x1, y1 = [float(v) for v in bbox]
            rect = fitz.Rect(x0, y0, x1, y1) & page.rect
            if rect.is_empty:
                return self.get_document_info(sid)

            if mode == "inpaint":
                scale = 3.0
                pad_pt = 12.0
                ctx_rect = fitz.Rect(
                    max(page.rect.x0, rect.x0 - pad_pt),
                    max(page.rect.y0, rect.y0 - pad_pt),
                    min(page.rect.x1, rect.x1 + pad_pt),
                    min(page.rect.y1, rect.y1 + pad_pt),
                )
                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=ctx_rect, alpha=False)
                bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), dtype=np.uint8), cv2.IMREAD_COLOR)
                h, w = bgr.shape[:2]

                mx0 = max(0, int((rect.x0 - ctx_rect.x0) * scale))
                my0 = max(0, int((rect.y0 - ctx_rect.y0) * scale))
                mx1 = min(w, int((rect.x1 - ctx_rect.x0) * scale))
                my1 = min(h, int((rect.y1 - ctx_rect.y0) * scale))
                mask = np.zeros((h, w), dtype=np.uint8)
                mask[my0:my1, mx0:mx1] = 255

                inpainted = cv2.inpaint(bgr, mask, inpaintRadius=5, flags=cv2.INPAINT_TELEA)
                crop_rgb = cv2.cvtColor(inpainted[my0:my1, mx0:mx1], cv2.COLOR_BGR2RGB)
                buf = io.BytesIO()
                Image.fromarray(crop_rgb).save(buf, format="PNG")
                page.insert_image(rect, stream=buf.getvalue(), overlay=True, keep_proportion=False)
            else:
                page.add_redact_annot(rect, fill=None)
                page.apply_redactions(
                    images=fitz.PDF_REDACT_IMAGE_REMOVE,
                    graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                    text=fitz.PDF_REDACT_TEXT_NONE,
                )

            new_bytes = doc.tobytes(garbage=3, deflate=True)
            session.push_state(new_bytes)
            return self.get_document_info(sid)
        finally:
            doc.close()

    def sample_region_colors(self, sid: str, page_index: int, bbox: List[float]) -> Dict[str, str]:
        """Sample dominant foreground (dark) & background (light) colors from any drawn region."""
        scale = 2.5
        png_bytes, _, _ = self.render_page_png(sid, page_index, zoom=scale)
        bgr = cv2.imdecode(np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        fg, bg = self._sample_qr_colors(
            bgr, bbox[0] * scale, bbox[1] * scale, bbox[2] * scale, bbox[3] * scale
        )
        return {"fg_color": fg, "bg_color": bg}

    def export_region_png(
        self, sid: str, page_index: int, bbox: List[float], zoom: float = 3.0
    ) -> bytes:
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            rect = fitz.Rect(*[float(v) for v in bbox]) & page.rect
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect, alpha=False)
            return pix.tobytes("png")
        finally:
            doc.close()

    # -----------------------------------------------------------------------
    # Smart Watermark & Editor Stamp Cleaner (All Pages in One Click!)
    # -----------------------------------------------------------------------

    def detect_watermarks(self, sid: str) -> Dict[str, Any]:
        """
        Scan the entire PDF for common removable watermarks & editor stamps:
          1. Stamp / Watermark annotations across pages
          2. Repeated identical text spans (e.g. trial stamps, DRAFT, headers/footers)
          3. Known watermark/demo text patterns (e.g. pdf-xchange, tracker-software, demo, trial)
          4. Repeated small corner stamp images appearing on multiple pages
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            page_count = len(doc)
            known_keywords = (
                "pdf-xchange",
                "pdfxchange",
                "tracker-software",
                "tracker software",
                "demo",
                "trial",
                "evaluation",
                "unregistered",
                "watermark",
                "draft",
                "sample",
                "confidential",
                "do not copy",
                "created with",
                "edited with",
                "click to buy",
            )

            annot_groups: Dict[str, Dict[str, Any]] = {}
            text_occurrences: Dict[str, Dict[str, Any]] = {}
            img_occurrences: Dict[Tuple[int, int, int], Dict[str, Any]] = {}

            for p_idx, page in enumerate(doc):
                # 1. Stamp / Watermark / FreeText annotations
                annots = page.annots()
                if annots:
                    for annot in annots:
                        atype = annot.type[1] if annot.type else "Annot"
                        if atype in ("Stamp", "Watermark", "FreeText", "Text"):
                            info = annot.info or {}
                            content = (info.get("content") or info.get("subject") or atype).strip()
                            key = f"{atype}:{content[:40]}"
                            if key not in annot_groups:
                                annot_groups[key] = {
                                    "id": f"wm-annot-{len(annot_groups)}",
                                    "kind": "annot",
                                    "label": f"{atype} Annotation",
                                    "text": content,
                                    "pages": set(),
                                    "count": 0,
                                    "annot_type": atype,
                                }
                            annot_groups[key]["pages"].add(p_idx)
                            annot_groups[key]["count"] += 1

                # 2. Text spans (check keywords + repeated corner/identical text)
                tdict = page.get_text("dict")
                pw, ph = page.rect.width, page.rect.height
                for block in tdict.get("blocks", []):
                    if block.get("type") != 0:
                        continue
                    for line in block.get("lines", []):
                        line_text = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                        if not line_text or len(line_text) < 2:
                            continue
                        low = line_text.lower()
                        lb = line.get("bbox", [0, 0, 0, 0])
                        in_corner_band = (lb[1] < ph * 0.14) or (lb[3] > ph * 0.86)
                        is_keyword = any(k in low for k in known_keywords)

                        if line_text not in text_occurrences:
                            text_occurrences[line_text] = {
                                "text": line_text,
                                "pages": set(),
                                "count": 0,
                                "is_keyword": is_keyword,
                                "in_corner": in_corner_band,
                            }
                        rec = text_occurrences[line_text]
                        rec["pages"].add(p_idx)
                        rec["count"] += 1
                        rec["is_keyword"] = rec["is_keyword"] or is_keyword
                        rec["in_corner"] = rec["in_corner"] or in_corner_band

                # 3. Small corner stamp images repeated on pages
                for info in page.get_image_info(xrefs=True):
                    xref = int(info.get("xref", 0))
                    if xref <= 0:
                        continue
                    bb = info.get("bbox", [0, 0, 0, 0])
                    rw, rh = bb[2] - bb[0], bb[3] - bb[1]
                    if rw > pw * 0.45 and rh > ph * 0.45:
                        continue
                    in_corner = (bb[1] < ph * 0.18) or (bb[3] > ph * 0.82)
                    if not in_corner:
                        continue
                    sig = (xref, round(bb[0] / 5) * 5, round(bb[1] / 5) * 5)
                    if sig not in img_occurrences:
                        img_occurrences[sig] = {
                            "xref": xref,
                            "bbox": [round(float(v), 2) for v in bb],
                            "pages": set(),
                            "count": 0,
                        }
                    img_occurrences[sig]["pages"].add(p_idx)
                    img_occurrences[sig]["count"] += 1

            candidates: List[Dict[str, Any]] = []

            for g in annot_groups.values():
                candidates.append(
                    {
                        "id": g["id"],
                        "kind": "annot",
                        "label": g["label"],
                        "value": g["text"],
                        "annot_type": g["annot_type"],
                        "page_count": len(g["pages"]),
                        "count": g["count"],
                        "score": 100 + g["count"],
                    }
                )

            for rec in text_occurrences.values():
                pc = len(rec["pages"])
                is_repeated = page_count > 1 and pc >= 2 and rec["in_corner"]
                if not rec["is_keyword"] and not is_repeated:
                    continue
                candidates.append(
                    {
                        "id": f"wm-txt-{len(candidates)}",
                        "kind": "text",
                        "label": "Editor / Keyword Stamp" if rec["is_keyword"] else "Repeated Corner Text",
                        "value": rec["text"],
                        "page_count": pc,
                        "count": rec["count"],
                        "score": (80 if rec["is_keyword"] else 40) + pc * 5,
                    }
                )

            for im in img_occurrences.values():
                pc = len(im["pages"])
                if page_count > 1 and pc < 2:
                    continue
                if page_count == 1:
                    continue
                candidates.append(
                    {
                        "id": f"wm-img-{im['xref']}",
                        "kind": "image",
                        "label": "Repeated Corner Stamp Image",
                        "value": f"Image xref #{im['xref']}",
                        "xref": im["xref"],
                        "bbox": im["bbox"],
                        "page_count": pc,
                        "count": im["count"],
                        "score": 60 + pc * 5,
                    }
                )

            candidates.sort(key=lambda x: -x["score"])
            return {"total_pages": page_count, "watermarks": candidates[:40]}
        finally:
            doc.close()

    def remove_watermark(
        self,
        sid: str,
        kind: str,
        value: str,
        scope: str = "all",
        page_index: int = 0,
        xref: Optional[int] = None,
        bbox: Optional[List[float]] = None,
        annot_type: Optional[str] = None,
        case_sensitive: bool = False,
    ) -> Dict[str, Any]:
        """
        Remove a watermark/stamp cleanly across the whole PDF (or just the current page)
        WITHOUT painting white boxes over underlying logos, text, or graphics.
        """
        session = self.get_session(sid)
        doc = fitz.open(stream=session.doc_bytes, filetype="pdf")
        try:
            target_pages = [doc[page_index]] if scope == "page" else list(doc)
            removed_count = 0

            for page in target_pages:
                if kind == "annot":
                    annots = list(page.annots() or [])
                    for annot in annots:
                        atype = annot.type[1] if annot.type else ""
                        if annot_type and atype != annot_type:
                            continue
                        info = annot.info or {}
                        content = (info.get("content") or info.get("subject") or atype).strip()
                        if not value or value.lower() in content.lower():
                            page.delete_annot(annot)
                            removed_count += 1

                elif kind == "text":
                    needle = value if case_sensitive else value.lower()
                    if not needle.strip():
                        continue
                    tdict = page.get_text("dict")
                    rects_to_redact: List[fitz.Rect] = []
                    for block in tdict.get("blocks", []):
                        if block.get("type") != 0:
                            continue
                        for line in block.get("lines", []):
                            spans = line.get("spans", [])
                            line_str = "".join(s.get("text", "") for s in spans)
                            cmp_line = line_str if case_sensitive else line_str.lower()
                            if needle in cmp_line:
                                # Redact matching full line or exact matching spans transparently
                                exact_span_hits = [
                                    s for s in spans
                                    if needle in (s.get("text", "") if case_sensitive else s.get("text", "").lower())
                                ]
                                targets = exact_span_hits if exact_span_hits else spans
                                for sp in targets:
                                    x0, y0, x1, y1 = sp["bbox"]
                                    rects_to_redact.append(fitz.Rect(x0 - 0.5, y0 + 0.3, x1 + 0.5, y1 - 0.3))
                                    removed_count += 1

                    if rects_to_redact:
                        for r in rects_to_redact:
                            page.add_redact_annot(r, fill=None)
                        page.apply_redactions(
                            images=fitz.PDF_REDACT_IMAGE_NONE,
                            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                            text=fitz.PDF_REDACT_TEXT_REMOVE,
                        )

                elif kind == "image":
                    matched = False
                    for info in page.get_image_info(xrefs=True):
                        if xref and int(info.get("xref", 0)) == xref:
                            r = fitz.Rect(info["bbox"])
                            page.add_redact_annot(r, fill=None)
                            matched = True
                            removed_count += 1
                    if not matched and bbox:
                        page.add_redact_annot(fitz.Rect(*bbox), fill=None)
                        matched = True
                        removed_count += 1
                    if matched:
                        page.apply_redactions(
                            images=fitz.PDF_REDACT_IMAGE_REMOVE,
                            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                            text=fitz.PDF_REDACT_TEXT_NONE,
                        )

            if removed_count > 0:
                new_bytes = doc.tobytes(garbage=3, deflate=True)
                session.push_state(new_bytes)

            return {"removed": removed_count, "info": self.get_document_info(sid)}
        finally:
            doc.close()

    def register_custom_font(self, sid: str, filename: str, font_bytes: bytes) -> Dict[str, Any]:
        session = self.get_session(sid)
        safe_fn = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
        out_path = session.extracted_fonts_dir / safe_fn
        out_path.write_bytes(font_bytes)

        display_name = Path(safe_fn).stem
        try:
            f = fitz.Font(fontfile=str(out_path))
            if f.name:
                display_name = f.name
        except Exception:
            pass

        fid = f"custom:{safe_fn}"
        session.custom_fonts[fid] = {
            "id": fid,
            "name": f"{display_name} (Uploaded)",
            "path": str(out_path),
            "source": "custom",
        }
        return session.custom_fonts[fid]
