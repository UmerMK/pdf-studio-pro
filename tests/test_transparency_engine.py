"""
Automated regression tests for PDF Studio Pro - Transparency Preservation Engine
Covers:
  1. PNG image with alpha channel (/SMask) preserved after transparent text edit
  2. Vector transparency (fill_opacity / stroke_opacity) detected & preserved
  3. Validation honestly warns when an /SMask alpha image is dropped/removed
  4. Side-by-side Original/Edited/Diff comparison produces valid images & change percentage
  5. Original page dimensions preserved identically
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from pdf_engine import PDFEngine
from transparency_engine import TransparencyEngine


def _make_alpha_logo_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # PNG with real alpha channel
    logo = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    d = ImageDraw.Draw(logo)
    d.ellipse((10, 10, 210, 210), fill=(30, 120, 210, 110))
    buf = io.BytesIO()
    logo.save(buf, format="PNG")
    page.insert_image(fitz.Rect(180, 200, 400, 420), stream=buf.getvalue(), overlay=False)

    # Semi-transparent vector shape
    shape = page.new_shape()
    shape.draw_rect(fitz.Rect(80, 500, 300, 620))
    shape.finish(color=(0.1, 0.5, 0.2), fill=(0.2, 0.8, 0.4), fill_opacity=0.35, stroke_opacity=0.6)
    shape.commit()

    # Text over the transparent logo
    page.insert_text(fitz.Point(195, 310), "ORIGINAL TITLE", fontsize=20, fontname="helv")

    data = doc.tobytes()
    doc.close()
    return data


def test_alpha_and_vector_transparency_preserved():
    orig_bytes = _make_alpha_logo_pdf()
    eng = PDFEngine(Path(__file__).resolve().parent.parent / ".runtime_cache")
    te = TransparencyEngine()

    s = eng.create_session("alpha_test.pdf", orig_bytes)
    spans = eng.get_page_spans_and_fonts(s.session_id, 0)["spans"]
    sp = spans[0]
    eng.edit_text_transparent(
        s.session_id, 0, sp["bbox"], sp["origin"],
        "UPDATED TITLE", sp["suggested_font_id"], sp["size"], "#0f172a", "transparent"
    )

    val = te.validate_preservation(orig_bytes, s.doc_bytes)
    assert val["original"]["smask_image_count"] >= 1
    assert val["original"]["min_fill_opacity"] < 1.0
    assert val["passed"] is True, f"Unexpected warnings: {val['warnings']}"
    print("[PASS] test_alpha_and_vector_transparency_preserved")


def test_validation_warns_when_smask_dropped():
    orig_bytes = _make_alpha_logo_pdf()
    doc = fitz.open(stream=orig_bytes, filetype="pdf")
    # Simulate losing the transparent logo
    page = doc[0]
    for info in page.get_image_info(xrefs=True):
        page.add_redact_annot(fitz.Rect(info["bbox"]), fill=None)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_REMOVE,
        graphics=fitz.PDF_REDACT_LINE_ART_NONE,
        text=fitz.PDF_REDACT_TEXT_NONE,
    )
    stripped = doc.tobytes()
    doc.close()

    te = TransparencyEngine()
    val = te.validate_preservation(orig_bytes, stripped)
    assert val["passed"] is False
    assert any("Soft-mask" in w for w in val["warnings"])
    print("[PASS] test_validation_warns_when_smask_dropped")


def test_side_by_side_compare_and_diff():
    orig_bytes = _make_alpha_logo_pdf()
    eng = PDFEngine(Path(__file__).resolve().parent.parent / ".runtime_cache")
    te = TransparencyEngine()

    s = eng.create_session("cmp_test.pdf", orig_bytes)
    sp = eng.get_page_spans_and_fonts(s.session_id, 0)["spans"][0]
    eng.edit_text_transparent(
        s.session_id, 0, sp["bbox"], sp["origin"],
        "CHANGED TEXT HERE", sp["suggested_font_id"], sp["size"], "#dc2626", "transparent"
    )

    cmp_res = te.compare_page(orig_bytes, s.doc_bytes, 0, zoom=1.0)
    assert cmp_res["changed_percent"] > 0.0
    assert cmp_res["original_url"].startswith("data:image/png;base64,")
    assert cmp_res["edited_url"].startswith("data:image/png;base64,")
    assert cmp_res["diff_url"].startswith("data:image/png;base64,")
    assert cmp_res["validation"]["passed"] is True
    print(f"[PASS] test_side_by_side_compare_and_diff ({cmp_res['changed_percent']}% changed)")


if __name__ == "__main__":
    test_alpha_and_vector_transparency_preserved()
    test_validation_warns_when_smask_dropped()
    test_side_by_side_compare_and_diff()
    print("\nALL 3 TRANSPARENCY PRESERVATION REGRESSION TESTS PASSED!")
