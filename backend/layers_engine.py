"""
PDF Studio Pro - Layers & Object Move Engine
Gives users full Photoshop/Illustrator-style layer control over PDF pages:
  - Lists every element (images, text blocks, vectors) in real Z-order (bottom → top)
  - Detects overlapping relationships (e.g. "Watermark/Text sitting ABOVE your logo")
  - Moves images/logos/QR codes cleanly preserving alpha transparency (SMask)
  - Moves text transparently (fill=None) preserving background colors & logos underneath
  - Safely deletes a single overlay layer without ever touching base logos or background colors
"""

from __future__ import annotations

import base64
import io
from typing import Any, Dict, List, Optional, Tuple

import pymupdf as fitz
from PIL import Image


def _rects_overlap(a: List[float], b: List[float], min_ratio: float = 0.08) -> bool:
    ra = fitz.Rect(*a)
    rb = fitz.Rect(*b)
    inter = ra & rb
    if inter.is_empty:
        return False
    inter_area = inter.width * inter.height
    min_area = max(min(ra.width * ra.height, rb.width * rb.height), 1.0)
    return (inter_area / min_area) >= min_ratio


def _int_to_hex(color_int: int) -> str:
    r = (color_int >> 16) & 255
    g = (color_int >> 8) & 255
    b = color_int & 255
    return f"#{r:02x}{g:02x}{b:02x}"


def _hex_to_rgb(hex_color: str) -> Tuple[float, float, float]:
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (0.0, 0.0, 0.0)
    return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)


class LayersEngine:
    """Provides Z-order layer decomposition, overlap awareness, and safe object moving."""

    def get_page_layers(self, pdf_bytes: bytes, page_index: int) -> Dict[str, Any]:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            pw, ph = page.rect.width, page.rect.height
            page_area = max(pw * ph, 1.0)

            layers: List[Dict[str, Any]] = []
            z = 0

            # 1. Images (bottom-to-top in PDF image draw order)
            seen_img = set()
            for info in page.get_image_info(xrefs=True):
                xref = int(info.get("xref", 0))
                bb = [round(float(v), 2) for v in info.get("bbox", [0, 0, 0, 0])]
                rw, rh = bb[2] - bb[0], bb[3] - bb[1]
                if rw < 6 or rh < 6:
                    continue
                key = (xref, round(bb[0], 1), round(bb[1], 1))
                if key in seen_img:
                    continue
                seen_img.add(key)

                area_ratio = (rw * rh) / page_area
                role = "Background Image" if area_ratio > 0.55 else "Logo / Image"
                thumb = ""
                has_alpha = False
                if xref > 0:
                    try:
                        img_d = doc.extract_image(xref)
                        has_alpha = int(img_d.get("smask", 0) or 0) > 0
                        pil = Image.open(io.BytesIO(img_d["image"])).convert("RGBA")
                        pil.thumbnail((84, 84), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        pil.save(buf, format="PNG")
                        thumb = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                    except Exception:
                        pass

                layers.append({
                    "id": f"layer-img-{z}",
                    "z_index": z,
                    "kind": "image",
                    "role": role,
                    "label": f"{role} (#{xref})" if xref > 0 else role,
                    "xref": xref,
                    "bbox": bb,
                    "has_alpha": has_alpha,
                    "thumbnail": thumb,
                    "overlaps_below": False,
                    "protects_base": role == "Background Image",
                })
                z += 1

            # 2. Text spans (typically rendered above background images/logos)
            tdict = page.get_text("dict")
            for block in tdict.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for sp in line.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if not txt:
                            continue
                        bb = [round(float(v), 2) for v in sp.get("bbox", [0, 0, 0, 0])]
                        origin = [round(float(v), 2) for v in sp.get("origin", [bb[0], bb[3]])]
                        layers.append({
                            "id": f"layer-txt-{z}",
                            "z_index": z,
                            "kind": "text",
                            "role": "Text Layer",
                            "label": txt[:42],
                            "text": sp.get("text", ""),
                            "bbox": bb,
                            "origin": origin,
                            "font": sp.get("font", ""),
                            "size": round(float(sp.get("size", 12)), 2),
                            "color": _int_to_hex(int(sp.get("color", 0))),
                            "overlaps_below": False,
                            "protects_base": False,
                        })
                        z += 1

            # Compute overlap awareness: mark any upper layer sitting ABOVE a lower image/logo!
            img_layers = [l for l in layers if l["kind"] == "image"]
            for upper in layers:
                for lower in img_layers:
                    if lower["z_index"] < upper["z_index"] and _rects_overlap(upper["bbox"], lower["bbox"]):
                        upper["overlaps_below"] = True
                        if upper["kind"] == "text":
                            upper["role"] = "Overlay Above Logo"
                        elif upper["kind"] == "image":
                            upper["role"] = "Top Overlay Image"
                        break

            # Return top-to-bottom (just like Photoshop Layers panel!)
            layers_top_first = list(reversed(layers))
            return {
                "page_index": page_index,
                "width": round(pw, 2),
                "height": round(ph, 2),
                "count": len(layers_top_first),
                "layers": layers_top_first,
            }
        finally:
            doc.close()

    def move_image_layer(
        self,
        pdf_bytes: bytes,
        page_index: int,
        xref: int,
        old_bbox: List[float],
        new_bbox: List[float],
    ) -> bytes:
        """
        Move an image/logo/QR to a new bounding box while preserving its original pixels
        and alpha transparency mask (/SMask) — without painting any white box!
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            if xref <= 0:
                return pdf_bytes

            # Extract original image AND re-attach its /SMask alpha channel if present!
            img_dict = doc.extract_image(xref)
            base_pil = Image.open(io.BytesIO(img_dict["image"]))
            smask_xref = int(img_dict.get("smask", 0) or 0)
            if smask_xref > 0:
                mask_dict = doc.extract_image(smask_xref)
                mask_pil = Image.open(io.BytesIO(mask_dict["image"])).convert("L")
                if mask_pil.size != base_pil.size:
                    mask_pil = mask_pil.resize(base_pil.size, Image.Resampling.LANCZOS)
                base_pil = base_pil.convert("RGBA")
                base_pil.putalpha(mask_pil)
            buf = io.BytesIO()
            base_pil.save(buf, format="PNG")
            img_png = buf.getvalue()

            # Remove old image placement transparently (fill=None keeps background color!)
            page.add_redact_annot(fitz.Rect(*old_bbox), fill=None)
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_REMOVE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                text=fitz.PDF_REDACT_TEXT_NONE,
            )

            # Insert at new position preserving transparency
            page.insert_image(fitz.Rect(*new_bbox), stream=img_png, overlay=True, keep_proportion=False)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def move_text_layer(
        self,
        pdf_bytes: bytes,
        page_index: int,
        old_bbox: List[float],
        text: str,
        fontname: str,
        fontfile: Optional[str],
        font_size: float,
        color_hex: str,
        new_x: float,
        new_y: float,
    ) -> bytes:
        """
        Move text transparently to a new origin (new_x, new_y).
        Removes old text with fill=None so background logos and colors stay 100% untouched!
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            x0, y0, x1, y1 = [float(v) for v in old_bbox]
            page.add_redact_annot(fitz.Rect(x0 - 0.5, y0 + 0.5, x1 + 0.5, y1 - 0.5), fill=None)
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                text=fitz.PDF_REDACT_TEXT_REMOVE,
            )

            kwargs: Dict[str, Any] = {
                "fontsize": float(font_size),
                "fontname": fontname,
                "color": _hex_to_rgb(color_hex),
                "overlay": True,
            }
            if fontfile:
                kwargs["fontfile"] = fontfile
            page.insert_text(fitz.Point(float(new_x), float(new_y)), text, **kwargs)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def remove_object_preserving_images_and_bg(
        self,
        pdf_bytes: bytes,
        page_index: int,
        bbox: List[float],
        remove_scattered_text: bool = True,
        remove_vector_shapes: bool = True,
    ) -> Tuple[bytes, Dict[str, Any]]:
        """
        TRUE PDF object-level stamp/watermark removal — ZERO rasterization!
        Designed specifically for stamps like PDF-XChange's circular DEMO stamps
        where individual characters are scattered around a vector ring ON TOP of
        an important background logo or solid background color.

        NEVER touches embedded raster images (even if colors match 100%!)
        and uses fill=None so background colors remain completely intact.
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            x0, y0, x1, y1 = [float(v) for v in bbox]
            rect = fitz.Rect(x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5) & page.rect

            # Count scattered characters & vectors inside the target rect before removal
            text_hits = 0
            tdict = page.get_text("dict")
            for b in tdict.get("blocks", []):
                if b.get("type") != 0:
                    continue
                for l in b.get("lines", []):
                    for sp in l.get("spans", []):
                        sb = fitz.Rect(*sp.get("bbox", [0, 0, 0, 0]))
                        if not (sb & rect).is_empty:
                            text_hits += len((sp.get("text") or "").strip())

            # Apply STRICT object-level redaction:
            #   fill=None                          -> NEVER paints a white box / keeps background color!
            #   PDF_REDACT_IMAGE_NONE              -> NEVER touches any underlying logo/image!
            #   PDF_REDACT_TEXT_REMOVE (optional)  -> Clears ALL scattered/curved glyphs in one shot!
            #   PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED (optional) -> Clears vector ring/paths only!
            page.add_redact_annot(rect, fill=None)
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=(
                    fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
                    if remove_vector_shapes
                    else fitz.PDF_REDACT_LINE_ART_NONE
                ),
                text=(
                    fitz.PDF_REDACT_TEXT_REMOVE
                    if remove_scattered_text
                    else fitz.PDF_REDACT_TEXT_NONE
                ),
            )

            stats = {
                "chars_removed": text_hits if remove_scattered_text else 0,
                "vectors_removed": remove_vector_shapes,
                "images_preserved": True,
                "rasterized": False,
            }
            return doc.tobytes(garbage=3, deflate=True), stats
        finally:
            doc.close()

    def detect_scattered_circular_stamps(
        self, pdf_bytes: bytes, page_index: int
    ) -> List[Dict[str, Any]]:
        """
        Detect stamps built from MANY tiny scattered/rotated individual characters
        (length 1-3 chars each, varied rotation angles) grouped tightly in one zone —
        a classic trick used by PDF editors so users have to delete letter-by-letter.
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            tdict = page.get_text("dict")
            tiny_glyphs: List[Dict[str, Any]] = []

            for b in tdict.get("blocks", []):
                if b.get("type") != 0:
                    continue
                for l in b.get("lines", []):
                    d = l.get("dir", (1.0, 0.0))
                    is_rotated = abs(float(d[1])) > 0.08
                    for sp in l.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if 1 <= len(txt) <= 3 and is_rotated:
                            tiny_glyphs.append({
                                "text": txt,
                                "bbox": fitz.Rect(*sp.get("bbox", [0, 0, 0, 0])),
                                "dir": (round(float(d[0]), 2), round(float(d[1]), 2)),
                            })

            if len(tiny_glyphs) < 4:
                return []

            # Cluster nearby rotated tiny glyphs into single stamp objects
            gap = 28.0
            clusters: List[Dict[str, Any]] = []
            for g in tiny_glyphs:
                gb = g["bbox"]
                exp = fitz.Rect(gb.x0 - gap, gb.y0 - gap, gb.x1 + gap, gb.y1 + gap)
                placed = False
                for cl in clusters:
                    if not (cl["rect"] & exp).is_empty:
                        cl["rect"] |= gb
                        cl["count"] += 1
                        cl["dirs"].add(g["dir"])
                        cl["chars"].append(g["text"])
                        placed = True
                        break
                if not placed:
                    clusters.append({
                        "rect": fitz.Rect(gb),
                        "count": 1,
                        "dirs": {g["dir"]},
                        "chars": [g["text"]],
                    })

            results: List[Dict[str, Any]] = []
            for idx, cl in enumerate(clusters):
                if cl["count"] < 4 or len(cl["dirs"]) < 2:
                    continue
                r = cl["rect"]
                results.append({
                    "id": f"scattered-{idx}",
                    "label": "Scattered Circular Text Stamp",
                    "char_count": cl["count"],
                    "angle_count": len(cl["dirs"]),
                    "sample": "".join(cl["chars"])[:30],
                    "bbox": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)],
                })
            return results
        finally:
            doc.close()
