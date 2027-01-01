"""
PDF Studio Pro - Document Health & Preflight Diagnostics Module
Inspects a PDF document for common structural, font, image, transparency,
and security issues with severity levels: critical | warning | info | passed.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pymupdf as fitz


def _finding(severity: str, category: str, title: str, detail: str, suggestion: str = "", page: int = -1) -> Dict[str, Any]:
    return {
        "severity": severity,
        "category": category,
        "title": title,
        "detail": detail,
        "suggestion": suggestion,
        "page": page,
    }


class DocumentDiagnostics:
    """Comprehensive preflight & health inspector for PDF documents."""

    def analyze(self, pdf_bytes: bytes) -> Dict[str, Any]:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            findings: List[Dict[str, Any]] = []
            page_count = len(doc)

            if doc.is_encrypted:
                findings.append(_finding(
                    "warning", "security", "Document is encrypted",
                    "This PDF has encryption metadata enabled.",
                    "Ensure you have permission to edit and export decrypted copies if required."
                ))

            non_embedded_fonts = set()
            subset_fonts = set()
            low_res_images = 0
            degenerate_images = 0
            empty_pages = 0
            sig_count = 0
            annot_count = 0

            for p_idx, page in enumerate(doc):
                r = page.rect
                if r.width <= 0 or r.height <= 0:
                    findings.append(_finding(
                        "critical", "page", f"Invalid page dimensions on page {p_idx + 1}",
                        f"Reported size: {r.width} x {r.height} pt.",
                        "Inspect or recreate the page box.", page=p_idx
                    ))

                text_len = len((page.get_text("text") or "").strip())
                imgs = page.get_image_info(xrefs=True)
                drawings = page.get_drawings()
                if text_len == 0 and len(imgs) == 0 and len(drawings) == 0:
                    empty_pages += 1
                    findings.append(_finding(
                        "info", "page", f"Page {p_idx + 1} appears empty",
                        "No text, images, or vector paths detected.",
                        "Delete if accidental.", page=p_idx
                    ))

                for ft in page.get_fonts(full=True):
                    xref, ext, ftype, basefont = ft[0], ft[1], ft[2], ft[3]
                    if not xref or ext == "n/a":
                        non_embedded_fonts.add(basefont or "Unknown")
                    if "+" in (basefont or "") and len(basefont.split("+", 1)[0]) == 6:
                        subset_fonts.add(basefont)

                for info in imgs:
                    w_px = int(info.get("width", 0))
                    h_px = int(info.get("height", 0))
                    bb = info.get("bbox", [0, 0, 0, 0])
                    w_in = max((bb[2] - bb[0]) / 72.0, 0.01)
                    h_in = max((bb[3] - bb[1]) / 72.0, 0.01)
                    if w_px <= 2 and h_px <= 2:
                        degenerate_images += 1
                        continue
                    dpi_x = w_px / w_in
                    dpi_y = h_px / h_in
                    if min(dpi_x, dpi_y) < 96 and w_in > 0.5 and h_in > 0.5:
                        low_res_images += 1

                for w in (page.widgets() or []):
                    if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE:
                        sig_count += 1
                annot_count += len(list(page.annots() or []))

            if non_embedded_fonts:
                findings.append(_finding(
                    "warning", "fonts", f"{len(non_embedded_fonts)} non-embedded font(s)",
                    f"Examples: {', '.join(sorted(non_embedded_fonts)[:5])}",
                    "Use the Fonts tab to match installed system fonts or upload TTF/OTF files."
                ))
            else:
                findings.append(_finding(
                    "passed", "fonts", "All fonts embedded or standard",
                    "No missing font references detected."
                ))

            if subset_fonts:
                findings.append(_finding(
                    "info", "fonts", f"{len(subset_fonts)} subsetted font(s)",
                    "Editing subsetted text may require a replacement system font to avoid missing glyphs."
                ))

            if low_res_images > 0:
                findings.append(_finding(
                    "warning", "images", f"{low_res_images} low-resolution image(s) (<96 DPI)",
                    "These images may look blurry when printed.",
                    "Replace them with higher-resolution assets via the Objects tab if needed."
                ))
            else:
                findings.append(_finding(
                    "passed", "images", "Image resolution looks healthy",
                    "No large low-resolution images (<96 DPI) detected."
                ))

            if degenerate_images > 0:
                findings.append(_finding(
                    "info", "images", f"{degenerate_images} tiny 1x1 / 2x2 image artifact(s)",
                    "Filtered automatically from the Object Inspector."
                ))

            if sig_count > 0:
                findings.append(_finding(
                    "warning", "security", f"{sig_count} digital signature(s) present",
                    "Modifying a signed PDF can invalidate its cryptographic signature.",
                    "Always keep a backup of the original signed document."
                ))

            counts = {
                "critical": sum(1 for f in findings if f["severity"] == "critical"),
                "warning": sum(1 for f in findings if f["severity"] == "warning"),
                "info": sum(1 for f in findings if f["severity"] == "info"),
                "passed": sum(1 for f in findings if f["severity"] == "passed"),
            }
            return {
                "page_count": page_count,
                "empty_pages": empty_pages,
                "annotations": annot_count,
                "signatures": sig_count,
                "counts": counts,
                "findings": findings,
            }
        finally:
            doc.close()
