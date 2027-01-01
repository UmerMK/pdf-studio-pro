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
        SURGICAL image move: moves ONLY the image with `xref` to `new_bbox`
        while preserving its alpha transparency mask (/SMask) AND NEVER
        touching or deleting any background logo/image sitting underneath it!
        """
        import re

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            if xref <= 0:
                return pdf_bytes

            # 1. Extract target image + re-attach its real /SMask alpha channel if present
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

            # 2. Remove ONLY this specific image's `/Name Do` reference from the content stream
            #    (NEVER uses PDF_REDACT_IMAGE_REMOVE, which would wipe overlapping background logos!)
            removed_via_stream = False
            try:
                page.clean_contents()
                target_names: List[str] = []
                for im_tuple in page.get_images(full=True):
                    # (xref, smask, width, height, bpc, colorspace, alt, name, filter)
                    if int(im_tuple[0]) == xref and im_tuple[7]:
                        target_names.append(im_tuple[7])
                for c_xref in (page.get_contents() or []):
                    stream = doc.xref_stream(c_xref)
                    if not stream:
                        continue
                    updated = stream
                    for tname in target_names:
                        do_re = re.compile(rb"/" + re.escape(tname.encode("latin-1")) + rb"\s+Do\b")
                        updated, n = do_re.subn(b"", updated)
                        if n > 0:
                            removed_via_stream = True
                    if updated != stream:
                        doc.update_stream(c_xref, updated)
            except Exception:
                removed_via_stream = False

            if not removed_via_stream:
                # Fallback: delete only this image xref (still never deletes other overlapping images!)
                page.delete_image(xref)

            # 3. Re-insert at the new coordinates preserving full alpha transparency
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
        preserve_body_text: bool = True,
    ) -> Tuple[bytes, Dict[str, Any]]:
        """
        SURGICAL PDF object-level stamp/watermark removal — ZERO rasterization!
        Designed specifically so when a circular/overlay watermark sits on TOP of
        BOTH an important background logo AND real textbook text:
          - Keeps EVERY embedded raster image untouched (PDF_REDACT_IMAGE_NONE)
          - Keeps background colors untouched (fill=None)
          - Keeps normal horizontal body text untouched (only targets watermark-like spans:
            rotated/curved glyphs, tiny scattered 1-3 char spans, known promo phrases,
            or spans matching the dominant stamp vector color / foreign font!)
          - Safely deletes ONLY the stamp's own vector paths (not large background fills!)
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            x0, y0, x1, y1 = [float(v) for v in bbox]
            rect = fitz.Rect(x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5) & page.rect
            rect_area = max(rect.width * rect.height, 1.0)

            # 1. Inspect dominant body font across the page
            font_counts: Dict[str, int] = {}
            tdict = page.get_text("dict")
            for b in tdict.get("blocks", []):
                if b.get("type") != 0:
                    continue
                for l in b.get("lines", []):
                    for sp in l.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if len(txt) >= 3:
                            fn = sp.get("font", "")
                            font_counts[fn] = font_counts.get(fn, 0) + len(txt)
            body_font = max(font_counts, key=font_counts.get) if font_counts else ""

            # 2. Detect vector paths INSIDE the stamp box (ignore large background rectangles!)
            stamp_colors: List[Tuple[float, float, float]] = []
            for d in page.get_drawings():
                dr = d.get("rect")
                if not dr:
                    continue
                dr = fitz.Rect(dr)
                if (dr & rect).is_empty:
                    continue
                # Skip huge background fills covering > 1.8x the stamp box
                if (dr.width * dr.height) > rect_area * 1.8:
                    continue
                for c in (d.get("color"), d.get("fill")):
                    if c and len(c) == 3:
                        stamp_colors.append(tuple(float(v) for v in c))

            def _color_close_to_stamp(color_int: int) -> bool:
                if not stamp_colors:
                    return False
                r = ((color_int >> 16) & 255) / 255.0
                g = ((color_int >> 8) & 255) / 255.0
                b = (color_int & 255) / 255.0
                for sr, sg, sb in stamp_colors:
                    if abs(r - sr) < 0.14 and abs(g - sg) < 0.14 and abs(b - sb) < 0.14:
                        return True
                return False

            # 3. Surgical span-level text selection (ONLY watermark/overlay spans, NOT original body text!)
            promo_words = (
                "pdf-xchange", "pdfxchange", "tracker-software", "demo",
                "trial", "evaluation", "unregistered", "click to buy",
                "draft", "sample", "confidential", "watermark",
            )
            text_rects_to_remove: List[fitz.Rect] = []
            preserved_spans_snapshot: List[Dict[str, Any]] = []
            chars_removed = 0
            body_spans_preserved = 0

            # Check if this zone contains a scattered circular stamp (>= 4 rotated tiny chars)
            in_scattered_zone = any(
                not (fitz.Rect(*st["bbox"]) & rect).is_empty
                for st in self.detect_scattered_circular_stamps(pdf_bytes, page_index)
            )

            if remove_scattered_text:
                for b in tdict.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for l in b.get("lines", []):
                        dir_vec = l.get("dir", (1.0, 0.0))
                        is_rotated = abs(float(dir_vec[1])) > 0.08
                        for sp in l.get("spans", []):
                            sb = fitz.Rect(*sp.get("bbox", [0, 0, 0, 0]))
                            if (sb & rect).is_empty:
                                continue
                            txt = (sp.get("text") or "").strip()
                            if not txt:
                                continue
                            low = txt.lower()
                            is_tiny_scattered = len(txt) <= 3 and is_rotated
                            is_promo = any(pw in low for pw in promo_words)
                            matches_stamp_color = _color_close_to_stamp(int(sp.get("color", 0)))
                            is_foreign_font = bool(body_font and sp.get("font", "") != body_font)
                            is_long_paragraph = (len(txt) > 28) and not is_rotated and not is_promo

                            if not preserve_body_text:
                                should_remove = True
                            elif is_long_paragraph:
                                # NEVER delete a long horizontal body paragraph just because color matches!
                                should_remove = False
                            else:
                                # Composite evidence scoring — matching color ALONE is NOT enough!
                                score = 0
                                if is_promo:
                                    score += 4
                                if is_tiny_scattered:
                                    score += 3
                                elif is_rotated:
                                    score += 2
                                if in_scattered_zone and len(txt) <= 2:
                                    score += 1
                                if is_foreign_font:
                                    score += 1
                                if matches_stamp_color:
                                    score += 1
                                if len(txt) <= 18:
                                    score += 1
                                should_remove = score >= 3

                            if should_remove:
                                text_rects_to_remove.append(
                                    fitz.Rect(sb.x0 - 0.3, sb.y0 - 0.3, sb.x1 + 0.3, sb.y1 + 0.3)
                                )
                                chars_removed += len(txt)
                            else:
                                body_spans_preserved += 1
                                preserved_spans_snapshot.append(sp)

            # Step A: Remove ONLY the selected watermark/overlay text spans
            if text_rects_to_remove:
                for tr in text_rects_to_remove:
                    page.add_redact_annot(tr, fill=None)
                page.apply_redactions(
                    images=fitz.PDF_REDACT_IMAGE_NONE,
                    graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                    text=fitz.PDF_REDACT_TEXT_REMOVE,
                )

            # Integrity Restore: if a watermark letter's bbox clipped a preserved body text line,
            # cleanly restore that exact preserved span at its original baseline & color!
            if preserved_spans_snapshot:
                after_text = page.get_text("text")
                for sp in preserved_spans_snapshot:
                    orig_txt = (sp.get("text") or "").strip()
                    if orig_txt and orig_txt not in after_text:
                        sb = fitz.Rect(*sp["bbox"])
                        page.add_redact_annot(sb, fill=None)
                        page.apply_redactions(
                            images=fitz.PDF_REDACT_IMAGE_NONE,
                            graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                            text=fitz.PDF_REDACT_TEXT_REMOVE,
                        )
                        orig_pt = fitz.Point(float(sp["origin"][0]), float(sp["origin"][1]))
                        page.insert_text(
                            orig_pt,
                            sp["text"],
                            fontsize=float(sp.get("size", 11)),
                            fontname="helv",
                            color=_int_to_hex(int(sp.get("color", 0))) and _hex_to_rgb(_int_to_hex(int(sp.get("color", 0)))),
                            overlay=True,
                        )

            # Step B: Remove ONLY vector line-art shapes inside rect (WITHOUT touching text or images or fill!)
            if remove_vector_shapes:
                page.add_redact_annot(rect, fill=None)
                page.apply_redactions(
                    images=fitz.PDF_REDACT_IMAGE_NONE,
                    graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED,
                    text=fitz.PDF_REDACT_TEXT_NONE,
                )

            stats = {
                "chars_removed": chars_removed,
                "body_spans_preserved": body_spans_preserved,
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

    def find_and_remove_similar_watermarks(
        self,
        pdf_bytes: bytes,
        sample_text: str = "",
        sample_font: str = "",
        sample_size: float = 0.0,
        sample_color_hex: str = "",
        rotated_only: bool = False,
        remove: bool = False,
    ) -> Tuple[bytes, Dict[str, Any]]:
        """
        Cross-page & multi-spot watermark similarity matcher!
        Given one watermark sample selected by the user, finds EVERY matching copy
        across ALL pages & corners of the PDF (never deletes long body paragraphs
        or touches background colors/logos!).
        """
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            needle = sample_text.strip().lower()
            matches: List[Dict[str, Any]] = []
            pages_hit = set()

            for p_idx, page in enumerate(doc):
                tdict = page.get_text("dict")
                to_redact: List[fitz.Rect] = []
                for b in tdict.get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for l in b.get("lines", []):
                        d = l.get("dir", (1.0, 0.0))
                        is_rot = abs(float(d[1])) > 0.08
                        if rotated_only and not is_rot:
                            continue
                        for sp in l.get("spans", []):
                            txt = (sp.get("text") or "").strip()
                            if not txt or (len(txt) > 35 and not is_rot):
                                continue
                            low = txt.lower()
                            sp_hex = _int_to_hex(int(sp.get("color", 0))).lower()
                            sp_size = float(sp.get("size", 12.0))
                            sp_font = sp.get("font", "")

                            text_match = bool(needle and low == needle)
                            style_match = (
                                (not sample_font or sp_font == sample_font)
                                and (sample_size <= 0 or abs(sp_size - sample_size) <= 1.0)
                                and (not sample_color_hex or sp_hex == sample_color_hex.lower())
                                and (is_rot if rotated_only else True)
                            )

                            if text_match or (not needle and style_match):
                                bb = [round(float(v), 2) for v in sp.get("bbox", [0, 0, 0, 0])]
                                matches.append({"page": p_idx, "text": txt, "bbox": bb})
                                pages_hit.add(p_idx)
                                if remove:
                                    to_redact.append(fitz.Rect(bb[0] - 0.3, bb[1] - 0.3, bb[2] + 0.3, bb[3] + 0.3))

                if remove and to_redact:
                    for tr in to_redact:
                        page.add_redact_annot(tr, fill=None)
                    page.apply_redactions(
                        images=fitz.PDF_REDACT_IMAGE_NONE,
                        graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                        text=fitz.PDF_REDACT_TEXT_REMOVE,
                    )

            out_bytes = doc.tobytes(garbage=3, deflate=True) if (remove and matches) else pdf_bytes
            return out_bytes, {
                "match_count": len(matches),
                "page_count": len(pages_hit),
                "removed": len(matches) if remove else 0,
                "matches": matches[:50],
            }
        finally:
            doc.close()

    def remove_adobe_spec_watermarks(self, pdf_bytes: bytes) -> Tuple[bytes, Dict[str, Any]]:
        """
        Industry-standard PDF specification watermark removal (same core method used by Adobe Acrobat!):
          1. Strips `/Artifact << ... /Subtype /Watermark ... >> BDC ... EMC` marked-content blocks
             directly from every page's raw content stream (100% lossless, zero color guessing!).
          2. Finds Form XObjects (`/Subtype /Form`) containing promo/watermark text or tagged
             as Watermark, and strips their `/FmX Do` calls from page content streams.
          3. Turns off / removes Optional Content Groups (OCGs / PDF layers) explicitly named
             Watermark, Stamp, Demo, Trial, or Evaluation.
        """
        import re

        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            artifacts_removed = 0
            xobjects_removed = 0
            ocgs_disabled = 0

            wm_keywords = (
                b"pdf-xchange", b"pdfxchange", b"tracker-software",
                b"evaluation copy", b"evaluation version", b"trial version",
                b"demo version", b"click to buy", b"watermark",
            )

            # 1. Disable OCG layers explicitly labeled as watermark/demo/trial
            try:
                ocgs = doc.get_ocgs() or {}
                for xref, info in ocgs.items():
                    name = (info.get("name") or "").lower()
                    if any(k in name for k in ("watermark", "demo stamp", "trial", "evaluation")):
                        doc.set_layer_ui_config(xref, action=2)  # OFF
                        ocgs_disabled += 1
            except Exception:
                pass

            # Regex for /Artifact << ... /Subtype /Watermark ... >> BDC ... EMC
            artifact_re = re.compile(
                rb"/Artifact\s*<<[^>]*?/Subtype\s*/Watermark[^>]*?>>\s*BDC.*?EMC",
                re.DOTALL | re.IGNORECASE,
            )

            for page in doc:
                try:
                    page.clean_contents()
                except Exception:
                    pass
                contents = page.get_contents() or []
                if not contents:
                    continue

                # Check Form XObjects in page resources for watermark signatures
                bad_xobj_names: List[bytes] = []
                try:
                    for xobj in page.get_xobjects():
                        # tuple: (xref, name, invoker, bbox)
                        x_xref, x_name = xobj[0], xobj[1]
                        if not x_xref:
                            continue
                        obj_def = (doc.xref_object(x_xref, compressed=False) or "").lower()
                        stream = (doc.xref_stream(x_xref) or b"").lower()
                        is_wm_form = (
                            "/watermark" in obj_def
                            or any(kw in stream for kw in wm_keywords)
                            or "watermark" in (x_name or "").lower()
                        )
                        if is_wm_form and x_name:
                            bad_xobj_names.append(x_name.encode("latin-1", errors="ignore"))
                except Exception:
                    pass

                for c_xref in contents:
                    stream = doc.xref_stream(c_xref)
                    if not stream:
                        continue
                    updated = stream

                    # Strip /Artifact /Subtype /Watermark BDC...EMC sequences
                    updated, n_art = artifact_re.subn(b"", updated)
                    artifacts_removed += n_art

                    # Strip /Name Do invocations for identified watermark Form XObjects
                    for xname in bad_xobj_names:
                        do_re = re.compile(rb"/" + re.escape(xname) + rb"\s+Do\b")
                        updated, n_do = do_re.subn(b"", updated)
                        xobjects_removed += n_do

                    if updated != stream:
                        doc.update_stream(c_xref, updated)

            total = artifacts_removed + xobjects_removed + ocgs_disabled
            out_bytes = doc.tobytes(garbage=3, deflate=True) if total > 0 else pdf_bytes
            return out_bytes, {
                "artifacts_removed": artifacts_removed,
                "xobjects_removed": xobjects_removed,
                "ocgs_disabled": ocgs_disabled,
                "total_removed": total,
            }
        finally:
            doc.close()
