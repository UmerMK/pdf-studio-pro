"""
Automated tests for PDF Studio Pro - Document Diagnostics, Page Management & Thumbnail zoom fix
"""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf as fitz

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from document_diagnostics import DocumentDiagnostics
from page_manager import PageManager
import server


def _sample_pdf(pages: int = 2) -> bytes:
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=595, height=842)
        p.insert_text(fitz.Point(72, 120), f"Page {i + 1} Content", fontsize=16, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def test_diagnostics_reports_findings():
    dd = DocumentDiagnostics()
    report = dd.analyze(_sample_pdf(2))
    assert report["page_count"] == 2
    assert report["counts"]["passed"] >= 1
    assert isinstance(report["findings"], list)
    print(f"[PASS] test_diagnostics_reports_findings ({report['counts']})")


def test_page_manager_rotate_dup_blank_delete_reorder():
    pm = PageManager()
    orig = _sample_pdf(2)

    # Rotate
    rot = pm.rotate_page(orig, 0, 90)
    d = fitz.open(stream=rot, filetype="pdf")
    assert d[0].rotation == 90
    d.close()

    # Duplicate
    dup = pm.duplicate_page(orig, 0)
    d = fitz.open(stream=dup, filetype="pdf")
    assert len(d) == 3
    d.close()

    # Insert blank
    blank = pm.insert_blank_page(dup, 1)
    d = fitz.open(stream=blank, filetype="pdf")
    assert len(d) == 4
    d.close()

    # Delete
    deleted = pm.delete_page(blank, 1)
    d = fitz.open(stream=deleted, filetype="pdf")
    assert len(d) == 3
    d.close()

    # Reorder
    reordered = pm.reorder_pages(deleted, [2, 1, 0])
    d = fitz.open(stream=reordered, filetype="pdf")
    assert len(d) == 3
    d.close()

    print("[PASS] test_page_manager_rotate_dup_blank_delete_reorder")


def test_thumbnail_render_accepts_zoom_025():
    # Verify FastAPI route allows zoom=0.25 (previously failed HTTP 422 because ge=0.4!)
    render_route = next(r for r in server.app.routes if getattr(r, "path", "") == "/api/doc/{sid}/page/{page_index}/render")
    zoom_param = next(p for p in render_route.dependant.query_params if p.name == "zoom")
    # FastAPI stores numeric constraints in metadata
    ge_vals = [getattr(m, "ge", None) for m in (zoom_param.field_info.metadata or []) if hasattr(m, "ge")]
    assert ge_vals and ge_vals[0] <= 0.25, f"Expected zoom ge <= 0.25, got {ge_vals}"

    # Also verify real MuPDF rendering at zoom=0.25 produces valid PNG bytes
    pdf_bytes = _sample_pdf(1)
    s = server.engine.create_session("thumb.pdf", pdf_bytes)
    png_bytes, _, _ = server.engine.render_page_png(s.session_id, 0, zoom=0.25)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png_bytes) > 500
    print(f"[PASS] test_thumbnail_render_accepts_zoom_025 (ge={ge_vals[0]}, {len(png_bytes)} bytes PNG)")


def test_merge_and_export_range():
    pm = PageManager()
    pdf_a = _sample_pdf(2)
    pdf_b = _sample_pdf(1)

    merged = pm.merge_pdf(pdf_a, pdf_b)
    d = fitz.open(stream=merged, filetype="pdf")
    assert len(d) == 3
    d.close()

    exported = pm.export_range(merged, [0, 2], compress=True)
    d2 = fitz.open(stream=exported, filetype="pdf")
    assert len(d2) == 2
    d2.close()
    print("[PASS] test_merge_and_export_range")


if __name__ == "__main__":
    test_diagnostics_reports_findings()
    test_page_manager_rotate_dup_blank_delete_reorder()
    test_thumbnail_render_accepts_zoom_025()
    test_merge_and_export_range()
    print("\nALL 4 DIAGNOSTICS, PAGE MANAGER & THUMBNAIL TESTS PASSED!")
