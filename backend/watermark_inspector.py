"""
PDF Studio Pro - Intelligent Watermark Detection & Management Module
Performs forensic PDF structure analysis + visual classification without false positives:

  Categories:
    - third_party_branding (BLUE #3b82f6): Editor trial stamps, promo marks, appended late-revision overlays
    - user_watermark       (YELLOW #f59e0b): DRAFT, CONFIDENTIAL, SAMPLE, rotated translucent user stamps
    - official_security    (RED #ef4444): Digital signatures, official seals, certificate security markings (PROTECTED)
    - unknown              (GRAY #94a3b8): Ambiguous / uncertain objects (manual review only — never auto-removed)

Forensic signals:
  1. Incremental PDF update count (%%EOF revisions) — detects content appended AFTER the original save
  2. Document metadata timestamps (creationDate / modDate) vs. annotation/stamp timestamps
  3. Content-stream order (tail-appended objects) & font mismatch vs. body text
  4. Rotation angle, opacity/transparency, corner/edge placement, and cross-page repetition
  5. Optional Content Groups (OCG layers like "Watermark")
  6. Digital signature widgets (/Sig) and official seal/security cues
"""

from __future__ import annotations

import base64
import io
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image


CATEGORY_META: Dict[str, Dict[str, str]] = {
    "third_party_branding": {
        "label": "Third-Party Software Branding",
        "short": "Editor Branding",
        "color": "#3b82f6",
        "policy": "Removable with user permission",
    },
    "user_watermark": {
        "label": "User-Created Watermark",
        "short": "User Watermark",
        "color": "#f59e0b",
        "policy": "Removable with manual selection",
    },
    "official_security": {
        "label": "Official Security Marking",
        "short": "Protected Security",
        "color": "#ef4444",
        "policy": "PROTECTED — automatic removal blocked",
    },
    "unknown": {
        "label": "Unknown / Uncertain Object",
        "short": "Needs Review",
        "color": "#94a3b8",
        "policy": "Manual review required — never auto-removed",
    },
}

# Strict, unmistakable third-party PDF editor/trial phrases (low false-positive risk)
THIRD_PARTY_PHRASES = (
    "pdf-xchange",
    "pdfxchange",
    "tracker-software",
    "tracker software",
    "foxit phantompdf",
    "foxit pdf editor",
    "evaluation version",
    "evaluation copy",
    "trial version",
    "unregistered version",
    "demo version",
    "click to buy",
    "buy now to remove",
    "created with free",
    "edited with free",
    "wondershare pdfelement",
    "nitro pro trial",
    "smallpdf",
    "pdfguru",
    "sejda",
)

# Classic user-created watermark labels (checked only as short standalone/rotated/corner text!)
USER_WATERMARK_WORDS = {
    "draft",
    "confidential",
    "sample",
    "watermark",
    "do not copy",
    "internal use only",
    "copy",
    "specimen",
    "preliminary",
    "void",
    "paid",
    "approved",
}

# Official security / institutional / legal cues — ALWAYS protected (Category C, Red)
SECURITY_KEYWORDS = (
    "official seal",
    "notary",
    "certificate of",
    "certified true copy",
    "government of",
    "ministry of",
    "authenticated",
    "digitally signed",
    "digital signature",
    "security feature",
    "hologram",
    "tamper-evident",
    "embossed seal",
    "apostille",
    "passport",
    "national id",
)


def parse_pdf_date(raw: str) -> str:
    """Convert PDF date format D:20270101183000+04'00' to readable '2027-01-01 18:30'."""
    if not raw:
        return ""
    s = raw.strip()
    if s.startswith("D:"):
        s = s[2:]
    m = re.match(r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s)
    if not m:
        return raw[:20]
    y = m.group(1)
    mo = m.group(2) or "01"
    d = m.group(3) or "01"
    hh = m.group(4) or "00"
    mm = m.group(5) or "00"
    return f"{y}-{mo}-{d} {hh}:{mm}"


def analyze_incremental_revisions(pdf_bytes: bytes) -> Dict[str, Any]:
    """
    Count %%EOF incremental update markers inside raw PDF bytes.
    When an editor (like PDF-XChange free trial) stamps an existing PDF, it commonly
    appends an incremental update after the original %%EOF.
    """
    eof_positions = [m.start() for m in re.finditer(rb"%%EOF", pdf_bytes)]
    revision_count = len(eof_positions)
    has_incremental_updates = revision_count > 1

    # Detect late-added timestamp / producer hints inside the final appended tail
    tail_bytes = pdf_bytes[eof_positions[-2] :] if revision_count >= 2 else b""
    tail_text = tail_bytes.decode("latin-1", errors="ignore")
    tail_mentions_editor = any(
        k in tail_text.lower()
        for k in ("pdf-xchange", "tracker software", "foxit", "nitro", "pdfelement", "stamp", "watermark")
    )
    tail_dates = re.findall(r"D:(\d{8,14})", tail_text)
    last_tail_date = parse_pdf_date("D:" + tail_dates[-1]) if tail_dates else ""

    return {
        "revision_count": max(1, revision_count),
        "has_incremental_updates": has_incremental_updates,
        "tail_bytes_size": len(tail_bytes),
        "tail_mentions_editor": tail_mentions_editor,
        "last_revision_date": last_tail_date,
    }


def _compute_rotation_deg(line_dir: Tuple[float, float]) -> float:
    dx, dy = float(line_dir[0]), float(line_dir[1])
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return 0.0
    deg = math.degrees(math.atan2(dy, dx))
    return round(deg, 1)


def _crop_thumb(page_bgr: Optional[np.ndarray], scale: float, bbox: List[float], max_dim: int = 110) -> str:
    if page_bgr is None:
        return ""
    h, w = page_bgr.shape[:2]
    x0 = max(0, int(bbox[0] * scale) - 4)
    y0 = max(0, int(bbox[1] * scale) - 4)
    x1 = min(w, int(bbox[2] * scale) + 4)
    y1 = min(h, int(bbox[3] * scale) + 4)
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return ""
    rgb = cv2.cvtColor(page_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb)
    pil.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _detect_dominant_body_font(doc: fitz.Document) -> str:
    """Identify the document's main body font so foreign/stamped fonts stand out."""
    counts: Dict[str, int] = {}
    for page in doc:
        tdict = page.get_text("dict")
        for b in tdict.get("blocks", []):
            if b.get("type") != 0:
                continue
            for l in b.get("lines", []):
                for s in l.get("spans", []):
                    txt = (s.get("text") or "").strip()
                    if len(txt) < 3:
                        continue
                    fname = s.get("font", "")
                    counts[fname] = counts.get(fname, 0) + len(txt)
    if not counts:
        return ""
    return max(counts, key=counts.get)


class WatermarkInspector:
    """Intelligent, low-false-positive PDF Watermark Detection, Forensics & Safe Management."""

    def inspect(self, pdf_bytes: bytes) -> Dict[str, Any]:
        rev_info = analyze_incremental_revisions(pdf_bytes)
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            meta = doc.metadata or {}
            doc_created_raw = meta.get("creationDate") or ""
            doc_modified_raw = meta.get("modDate") or ""
            doc_created = parse_pdf_date(doc_created_raw)
            doc_modified = parse_pdf_date(doc_modified_raw)
            producer = meta.get("producer") or meta.get("creator") or "Unknown"
            body_font = _detect_dominant_body_font(doc)
            total_pages = len(doc)

            # Check PDF Optional Content Groups (layers)
            ocgs = {}
            try:
                ocgs = doc.get_ocgs() or {}
            except Exception:
                ocgs = {}
            watermark_layers = [
                v.get("name", "") for v in ocgs.values()
                if any(k in (v.get("name", "").lower()) for k in ("watermark", "stamp", "background", "demo"))
            ]

            findings: List[Dict[str, Any]] = []
            sig_count = 0
            text_page_map: Dict[str, List[int]] = {}

            # Pre-render thumbnails per page (moderate scale for speed)
            page_renders: Dict[int, Tuple[Optional[np.ndarray], float]] = {}
            for p_idx, page in enumerate(doc):
                scale = 1.25
                try:
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    bgr = cv2.imdecode(np.frombuffer(pix.tobytes("png"), dtype=np.uint8), cv2.IMREAD_COLOR)
                    page_renders[p_idx] = (bgr, scale)
                except Exception:
                    page_renders[p_idx] = (None, scale)

                # Index short text lines for repetition check
                tdict = page.get_text("dict")
                seen_on_page = set()
                for b in tdict.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for l in b.get("lines", []):
                        lt = "".join(s.get("text", "") for s in l.get("spans", [])).strip()
                        if 2 <= len(lt) <= 80 and lt not in seen_on_page:
                            seen_on_page.add(lt)
                            text_page_map.setdefault(lt, []).append(p_idx)

            fid = 1
            for p_idx, page in enumerate(doc):
                pw, ph = page.rect.width, page.rect.height
                bgr, scale = page_renders[p_idx]

                # 1. Digital Signature Widgets — ALWAYS Protected (Category C, Red)
                widgets = list(page.widgets() or [])
                for w in widgets:
                    if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                        sig_count += 1
                        bb = [round(float(v), 2) for v in w.rect]
                        findings.append(self._make_finding(
                            fid=f"wm-{fid}",
                            page_index=p_idx,
                            kind="signature",
                            category="official_security",
                            value=w.field_name or "Digital Signature",
                            bbox=bb,
                            confidence=0.99,
                            rotation=0.0,
                            opacity=1.0,
                            added_later=False,
                            timestamp=doc_modified or doc_created,
                            explanation="Official digital signature field (/Sig). Protected from automatic removal.",
                            thumbnail=_crop_thumb(bgr, scale, bb),
                        ))
                        fid += 1

                # 2. Annotations (Stamp / Watermark / FreeText) — check timestamps!
                for annot in list(page.annots() or []):
                    atype = annot.type[1] if annot.type else "Annot"
                    if atype not in ("Stamp", "Watermark", "FreeText"):
                        continue
                    info = annot.info or {}
                    content = (info.get("content") or info.get("subject") or atype).strip()
                    low = content.lower()
                    bb = [round(float(v), 2) for v in annot.rect]
                    annot_created_raw = info.get("creationDate") or info.get("modDate") or ""
                    annot_ts = parse_pdf_date(annot_created_raw)
                    added_later = bool(
                        annot_created_raw and doc_created_raw and annot_created_raw > doc_created_raw
                    ) or rev_info["has_incremental_updates"]
                    opacity = round(float(annot.opacity if annot.opacity is not None else 1.0), 2)

                    if any(k in low for k in SECURITY_KEYWORDS):
                        cat, conf, why = (
                            "official_security", 0.94,
                            "Annotation contains official seal/security wording. Protected from removal.",
                        )
                    elif any(k in low for k in THIRD_PARTY_PHRASES):
                        cat, conf, why = (
                            "third_party_branding", 0.96,
                            f"{atype} annotation matches known third-party PDF editor branding."
                            + (" Added AFTER original document creation." if added_later else ""),
                        )
                    elif low in USER_WATERMARK_WORDS or any(w in low for w in ("draft", "confidential", "sample")):
                        cat, conf, why = (
                            "user_watermark", 0.88,
                            f"{atype} annotation looks like a user-created watermark ('{content[:30]}').",
                        )
                    elif atype in ("Stamp", "Watermark"):
                        cat, conf, why = (
                            "unknown", 0.58,
                            f"{atype} annotation detected without clear branding keywords. Please review manually.",
                        )
                    else:
                        continue

                    findings.append(self._make_finding(
                        fid=f"wm-{fid}",
                        page_index=p_idx,
                        kind="annot",
                        category=cat,
                        value=content,
                        bbox=bb,
                        confidence=conf,
                        rotation=0.0,
                        opacity=opacity,
                        added_later=added_later,
                        timestamp=annot_ts or doc_modified,
                        explanation=why,
                        annot_type=atype,
                        thumbnail=_crop_thumb(bgr, scale, bb),
                    ))
                    fid += 1

                # 3. Text lines — strict forensic scoring (NO normal body text false positives!)
                tdict = page.get_text("dict")
                all_lines = []
                for b in tdict.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for l in b.get("lines", []):
                        all_lines.append(l)

                total_lines = max(len(all_lines), 1)
                for line_idx, line in enumerate(all_lines):
                    spans = line.get("spans", [])
                    text = "".join(s.get("text", "") for s in spans).strip()
                    if not text or len(text) < 2:
                        continue
                    low = text.lower()
                    lb = [round(float(v), 2) for v in line.get("bbox", [0, 0, 0, 0])]
                    rot = _compute_rotation_deg(line.get("dir", (1.0, 0.0)))
                    is_rotated = abs(rot) >= 12.0 and abs(abs(rot) - 90.0) >= 8.0
                    in_corner = (lb[1] < ph * 0.12) or (lb[3] > ph * 0.88)
                    is_tail_object = line_idx >= max(total_lines - 3, 0)
                    font_name = spans[0].get("font", "") if spans else ""
                    foreign_font = bool(body_font and font_name and font_name != body_font)
                    pages_seen = len(text_page_map.get(text, []))
                    repeated_multi_page = total_pages > 1 and pages_seen >= 2
                    is_short_label = len(text) <= 32

                    # Signal matching (strict rules prevent flagging normal paragraphs!)
                    is_3p = any(p in low for p in THIRD_PARTY_PHRASES)
                    is_sec = any(k in low for k in SECURITY_KEYWORDS)
                    is_user_wm = (low in USER_WATERMARK_WORDS) or (
                        is_short_label and (is_rotated or in_corner) and any(w in low for w in ("draft", "confidential", "sample"))
                    )

                    cat = None
                    conf = 0.0
                    reasons: List[str] = []

                    if is_sec:
                        cat = "official_security"
                        conf = 0.90
                        reasons.append("Contains official security/seal/certificate phrasing")
                    elif is_3p:
                        cat = "third_party_branding"
                        conf = 0.92
                        reasons.append("Matches known third-party PDF editor trial/promo branding")
                        if is_tail_object:
                            conf = min(0.99, conf + 0.04)
                            reasons.append("Appended near end of page content stream")
                        if foreign_font:
                            conf = min(0.99, conf + 0.03)
                            reasons.append(f"Uses different font ({font_name}) than main body")
                    elif is_user_wm:
                        cat = "user_watermark"
                        conf = 0.82
                        reasons.append("Short standalone/overlay watermark wording")
                        if is_rotated:
                            conf = min(0.97, conf + 0.12)
                            reasons.append(f"Rotated {rot}° (typical overlay angle)")
                        if repeated_multi_page:
                            reasons.append(f"Repeated on {pages_seen}/{total_pages} pages")
                    elif is_rotated and is_short_label:
                        cat = "unknown"
                        conf = 0.56
                        reasons.append(f"Rotated short text ({rot}°) — manual review needed")
                    elif (
                        repeated_multi_page
                        and in_corner
                        and is_short_label
                        and is_tail_object
                        and foreign_font
                        and not re.match(r"^(page\s*)?\d+(\s*(of|/)\s*\d+)?$", low)
                    ):
                        cat = "unknown"
                        conf = 0.52
                        reasons.append(f"Repeated corner text on {pages_seen}/{total_pages} pages with different font")

                    if cat is None:
                        continue

                    added_later = bool(
                        (is_3p and is_tail_object)
                        or (rev_info["has_incremental_updates"] and is_tail_object and foreign_font)
                    )
                    if added_later and "Added after main content" not in " ".join(reasons):
                        reasons.append("Likely added later (tail stream / incremental save)")

                    findings.append(self._make_finding(
                        fid=f"wm-{fid}",
                        page_index=p_idx,
                        kind="text",
                        category=cat,
                        value=text,
                        bbox=lb,
                        confidence=round(conf, 2),
                        rotation=rot,
                        opacity=0.5 if is_rotated else 1.0,
                        added_later=added_later,
                        timestamp=rev_info["last_revision_date"] or doc_modified,
                        explanation="; ".join(reasons) + ".",
                        font=font_name,
                        thumbnail=_crop_thumb(bgr, scale, lb),
                    ))
                    fid += 1

                # 4. Repeated corner/stamp raster images on multi-page docs -> Unknown (manual review!)
                if total_pages > 1:
                    for img_info in page.get_image_info(xrefs=True):
                        xref = int(img_info.get("xref", 0))
                        if xref <= 0:
                            continue
                        bb = [round(float(v), 2) for v in img_info.get("bbox", [0, 0, 0, 0])]
                        rw, rh = bb[2] - bb[0], bb[3] - bb[1]
                        in_corner = (bb[1] < ph * 0.16) or (bb[3] > ph * 0.84)
                        if not in_corner or rw > pw * 0.35 or rh > ph * 0.35:
                            continue
                        # Count on how many pages this xref appears
                        xref_pages = sum(
                            1 for p2 in doc
                            if any(int(i2.get("xref", 0)) == xref for i2 in p2.get_image_info(xrefs=True))
                        )
                        if xref_pages >= 2:
                            findings.append(self._make_finding(
                                fid=f"wm-{fid}",
                                page_index=p_idx,
                                kind="image",
                                category="unknown",
                                value=f"Repeated corner image (xref #{xref})",
                                bbox=bb,
                                confidence=0.55,
                                rotation=0.0,
                                opacity=1.0,
                                added_later=rev_info["has_incremental_updates"],
                                timestamp=rev_info["last_revision_date"] or doc_modified,
                                explanation=f"Corner image repeated on {xref_pages}/{total_pages} pages. Could be your own school/company logo — manual review required.",
                                xref=xref,
                                thumbnail=_crop_thumb(bgr, scale, bb),
                            ))
                            fid += 1

            counts = {
                "all": len(findings),
                "third_party_branding": sum(1 for f in findings if f["category"] == "third_party_branding"),
                "user_watermark": sum(1 for f in findings if f["category"] == "user_watermark"),
                "official_security": sum(1 for f in findings if f["category"] == "official_security"),
                "unknown": sum(1 for f in findings if f["category"] == "unknown"),
            }

            return {
                "total_pages": total_pages,
                "timeline": {
                    "created": doc_created or "Unknown",
                    "modified": doc_modified or "Unknown",
                    "producer": producer,
                    "revision_count": rev_info["revision_count"],
                    "has_incremental_updates": rev_info["has_incremental_updates"],
                    "last_revision_date": rev_info["last_revision_date"],
                    "tail_mentions_editor": rev_info["tail_mentions_editor"],
                    "signature_count": sig_count,
                    "watermark_layers": watermark_layers,
                    "body_font": body_font or "None",
                },
                "counts": counts,
                "categories": CATEGORY_META,
                "watermarks": findings,
            }
        finally:
            doc.close()

    def _make_finding(
        self,
        fid: str,
        page_index: int,
        kind: str,
        category: str,
        value: str,
        bbox: List[float],
        confidence: float,
        rotation: float,
        opacity: float,
        added_later: bool,
        timestamp: str,
        explanation: str,
        thumbnail: str = "",
        font: str = "",
        xref: Optional[int] = None,
        annot_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        meta = CATEGORY_META[category]
        return {
            "id": fid,
            "page_index": page_index,
            "kind": kind,
            "category": category,
            "category_label": meta["short"],
            "color": meta["color"],
            "protected": category == "official_security",
            "policy": meta["policy"],
            "value": value,
            "bbox": bbox,
            "confidence": confidence,
            "rotation": rotation,
            "opacity": opacity,
            "added_later": added_later,
            "timestamp": timestamp or "—",
            "explanation": explanation,
            "font": font,
            "xref": xref,
            "annot_type": annot_type,
            "thumbnail": thumbnail,
        }
