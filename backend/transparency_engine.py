"""
PDF Studio Pro - Dedicated Transparency Preservation & Validation Engine
Independent module (does not modify the existing PDFEngine editing core).

Inspects, compares, and validates:
  1. Image alpha channels & soft masks (/SMask)
  2. Graphics-state transparency (/ExtGState: /ca fill opacity, /CA stroke opacity, /BM blend modes, /SMask)
  3. Transparency groups (/Group /S /Transparency, /I isolation, /K knockout)
  4. Optional Content Groups (OCG layers)
  5. Original page dimensions & coordinate systems
  6. Side-by-side Before/After rendering & pixel-difference map (OpenCV)
  7. Post-export validation by re-opening the exported PDF bytes
"""

from __future__ import annotations

import base64
import io
import re
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image


def _to_data_url_png(bgr_or_rgb: np.ndarray, is_bgr: bool = True) -> str:
    rgb = cv2.cvtColor(bgr_or_rgb, cv2.COLOR_BGR2RGB) if is_bgr else bgr_or_rgb
    pil = Image.fromarray(rgb)
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _render_page_bgr(doc: fitz.Document, page_index: int, zoom: float = 1.2) -> np.ndarray:
    page = doc[page_index]
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    arr = np.frombuffer(pix.tobytes("png"), dtype=np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


class TransparencyEngine:
    """Inspects PDF transparency structures, computes visual diffs, and validates exports."""

    def analyze_pdf(self, pdf_bytes: bytes) -> Dict[str, Any]:
        """Inspect all transparency-related structures in a PDF without modifying it."""
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            smask_images: List[Dict[str, Any]] = []
            blend_modes: set[str] = set()
            extgstate_count = 0
            fill_opacities: List[float] = []
            stroke_opacities: List[float] = []
            transparency_groups: List[Dict[str, Any]] = []
            page_dims: List[Dict[str, float]] = []
            seen_img_xrefs = set()

            for p_idx, page in enumerate(doc):
                r = page.rect
                page_dims.append({
                    "page": p_idx,
                    "width": round(float(r.width), 2),
                    "height": round(float(r.height), 2),
                })

                # Check images with alpha / soft masks (/SMask)
                for info in page.get_image_info(xrefs=True):
                    xref = int(info.get("xref", 0))
                    if xref <= 0 or xref in seen_img_xrefs:
                        continue
                    seen_img_xrefs.add(xref)
                    try:
                        img_obj = doc.extract_image(xref)
                        smask_xref = int(img_obj.get("smask", 0) or 0)
                        if smask_xref > 0:
                            smask_images.append({
                                "page": p_idx,
                                "xref": xref,
                                "smask_xref": smask_xref,
                                "width": int(img_obj.get("width", 0)),
                                "height": int(img_obj.get("height", 0)),
                            })
                    except Exception:
                        pass

                # Inspect page object dictionary for /Group /Transparency
                try:
                    p_obj = doc.xref_object(page.xref, compressed=False)
                    if "/Group" in p_obj and "/Transparency" in p_obj:
                        isolated = bool(re.search(r"/I\s+true", p_obj))
                        knockout = bool(re.search(r"/K\s+true", p_obj))
                        transparency_groups.append({
                            "page": p_idx,
                            "xref": page.xref,
                            "isolated": isolated,
                            "knockout": knockout,
                        })
                except Exception:
                    pass

            # Scan all PDF objects for ExtGState opacity (/ca, /CA), blend modes (/BM), and Form transparency groups
            for xref in range(1, doc.xref_length()):
                try:
                    obj_str = doc.xref_object(xref, compressed=False)
                except Exception:
                    continue
                if not obj_str:
                    continue

                if "/ExtGState" in obj_str or re.search(r"/(?:ca|CA)\s+[\d.]+", obj_str):
                    extgstate_count += 1
                    for m in re.finditer(r"/ca\s+([\d.]+)", obj_str):
                        val = float(m.group(1))
                        if val < 1.0:
                            fill_opacities.append(round(val, 3))
                    for m in re.finditer(r"/CA\s+([\d.]+)", obj_str):
                        val = float(m.group(1))
                        if val < 1.0:
                            stroke_opacities.append(round(val, 3))
                    for m in re.finditer(r"/BM\s+/([A-Za-z]+)", obj_str):
                        bm = m.group(1)
                        if bm != "Normal":
                            blend_modes.add(bm)

                if "/Subtype /Form" in obj_str and "/Transparency" in obj_str:
                    isolated = bool(re.search(r"/I\s+true", obj_str))
                    knockout = bool(re.search(r"/K\s+true", obj_str))
                    transparency_groups.append({
                        "page": -1,
                        "xref": xref,
                        "isolated": isolated,
                        "knockout": knockout,
                    })

            ocgs = {}
            try:
                ocgs = doc.get_ocgs() or {}
            except Exception:
                ocgs = {}

            return {
                "page_count": len(doc),
                "page_dims": page_dims,
                "smask_image_count": len(smask_images),
                "smask_images": smask_images[:50],
                "extgstate_count": extgstate_count,
                "fill_opacity_count": len(fill_opacities),
                "stroke_opacity_count": len(stroke_opacities),
                "min_fill_opacity": min(fill_opacities) if fill_opacities else 1.0,
                "min_stroke_opacity": min(stroke_opacities) if stroke_opacities else 1.0,
                "blend_modes": sorted(blend_modes),
                "transparency_group_count": len(transparency_groups),
                "transparency_groups": transparency_groups[:50],
                "ocg_layer_count": len(ocgs),
                "ocg_layers": [v.get("name", f"Layer {k}") for k, v in ocgs.items()],
            }
        finally:
            doc.close()

    def validate_preservation(
        self, original_bytes: bytes, edited_bytes: bytes
    ) -> Dict[str, Any]:
        """
        Re-open BOTH original and exported PDF bytes and verify transparency structures,
        layers, and page dimensions were preserved.
        """
        orig = self.analyze_pdf(original_bytes)
        edit = self.analyze_pdf(edited_bytes)
        warnings: List[str] = []

        if orig["page_count"] != edit["page_count"]:
            warnings.append(
                f"Page count changed ({orig['page_count']} → {edit['page_count']})."
            )
        else:
            for d0, d1 in zip(orig["page_dims"], edit["page_dims"]):
                if abs(d0["width"] - d1["width"]) > 0.5 or abs(d0["height"] - d1["height"]) > 0.5:
                    warnings.append(
                        f"Page {d0['page'] + 1} dimensions changed "
                        f"({d0['width']}×{d0['height']} → {d1['width']}×{d1['height']})."
                    )

        if edit["smask_image_count"] < orig["smask_image_count"]:
            warnings.append(
                f"Soft-mask/alpha images dropped ({orig['smask_image_count']} → {edit['smask_image_count']}). "
                "A transparent logo may have become opaque!"
            )

        if edit["transparency_group_count"] < orig["transparency_group_count"]:
            warnings.append(
                f"Transparency groups decreased ({orig['transparency_group_count']} → {edit['transparency_group_count']})."
            )

        if edit["ocg_layer_count"] < orig["ocg_layer_count"]:
            warnings.append(
                f"Optional-content layers decreased ({orig['ocg_layer_count']} → {edit['ocg_layer_count']})."
            )

        lost_bms = set(orig["blend_modes"]) - set(edit["blend_modes"])
        if lost_bms:
            warnings.append(f"Blend mode(s) no longer detected: {', '.join(sorted(lost_bms))}.")

        return {
            "passed": len(warnings) == 0,
            "status": "preserved" if len(warnings) == 0 else "warnings",
            "warnings": warnings,
            "original": orig,
            "edited": edit,
        }

    def compare_page(
        self, original_bytes: bytes, edited_bytes: bytes, page_index: int = 0, zoom: float = 1.2
    ) -> Dict[str, Any]:
        """Render Original, Edited, and highlighted Pixel-Difference visualization at equal resolution."""
        doc_orig = fitz.open(stream=original_bytes, filetype="pdf")
        doc_edit = fitz.open(stream=edited_bytes, filetype="pdf")
        try:
            idx_o = min(max(0, page_index), len(doc_orig) - 1)
            idx_e = min(max(0, page_index), len(doc_edit) - 1)
            bgr_o = _render_page_bgr(doc_orig, idx_o, zoom=zoom)
            bgr_e = _render_page_bgr(doc_edit, idx_e, zoom=zoom)

            # Match shape if dimensions changed
            if bgr_o.shape != bgr_e.shape:
                bgr_e = cv2.resize(bgr_e, (bgr_o.shape[1], bgr_o.shape[0]), interpolation=cv2.INTER_AREA)

            diff = cv2.absdiff(bgr_o, bgr_e)
            diff_gray = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)
            changed_mask = diff_gray > 10
            changed_pixels = int(np.count_nonzero(changed_mask))
            total_pixels = int(diff_gray.size)
            changed_pct = round((changed_pixels / max(total_pixels, 1)) * 100.0, 2)

            # Visual diff overlay: dim unchanged background, highlight edited pixels in bright magenta-red
            vis = (bgr_e.astype(np.float32) * 0.35).astype(np.uint8)
            vis[changed_mask] = [80, 40, 255]  # BGR bright red-magenta

            validation = self.validate_preservation(original_bytes, edited_bytes)
            return {
                "page_index": page_index,
                "changed_percent": changed_pct,
                "changed_pixels": changed_pixels,
                "original_url": _to_data_url_png(bgr_o, is_bgr=True),
                "edited_url": _to_data_url_png(bgr_e, is_bgr=True),
                "diff_url": _to_data_url_png(vis, is_bgr=True),
                "validation": validation,
            }
        finally:
            doc_orig.close()
            doc_edit.close()
