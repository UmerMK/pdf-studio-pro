"""
Automated tests for PDF Studio Pro - Layers & Object Move Engine
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from layers_engine import LayersEngine


def _make_layered_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    logo = Image.new("RGBA", (180, 180), (0, 0, 0, 0))
    d = ImageDraw.Draw(logo)
    d.ellipse((10, 10, 170, 170), fill=(25, 110, 210, 130))
    buf = io.BytesIO()
    logo.save(buf, format="PNG")
    page.insert_image(fitz.Rect(150, 200, 330, 380), stream=buf.getvalue(), overlay=False)
    page.insert_text(fitz.Point(170, 290), "OVERLAY TEXT", fontsize=18, fontname="helv")
    data = doc.tobytes()
    doc.close()
    return data


def test_layers_detects_overlap_above_logo():
    le = LayersEngine()
    res = le.get_page_layers(_make_layered_pdf(), 0)
    assert res["count"] == 2
    txt_layer = [l for l in res["layers"] if l["kind"] == "text"][0]
    img_layer = [l for l in res["layers"] if l["kind"] == "image"][0]
    assert txt_layer["overlaps_below"] is True
    assert txt_layer["role"] == "Overlay Above Logo"
    assert img_layer["has_alpha"] is True
    print("[PASS] test_layers_detects_overlap_above_logo")


def test_move_image_preserves_alpha():
    le = LayersEngine()
    orig = _make_layered_pdf()
    img_layer = [l for l in le.get_page_layers(orig, 0)["layers"] if l["kind"] == "image"][0]
    x0, y0, x1, y1 = img_layer["bbox"]
    moved = le.move_image_layer(orig, 0, img_layer["xref"], img_layer["bbox"], [x0 + 50, y0 + 30, x1 + 50, y1 + 30])

    after = [l for l in le.get_page_layers(moved, 0)["layers"] if l["kind"] == "image"][0]
    assert abs(after["bbox"][0] - (x0 + 50)) < 1.5
    assert abs(after["bbox"][1] - (y0 + 30)) < 1.5
    assert after["has_alpha"] is True
    print("[PASS] test_move_image_preserves_alpha")


def test_move_text_keeps_logo_intact():
    le = LayersEngine()
    orig = _make_layered_pdf()
    txt_layer = [l for l in le.get_page_layers(orig, 0)["layers"] if l["kind"] == "text"][0]
    moved = le.move_text_layer(
        orig, 0, txt_layer["bbox"], txt_layer["text"],
        "helv", None, txt_layer["size"], txt_layer["color"],
        txt_layer["origin"][0], txt_layer["origin"][1] + 200,
    )

    after = le.get_page_layers(moved, 0)
    assert after["count"] == 2
    img_after = [l for l in after["layers"] if l["kind"] == "image"][0]
    txt_after = [l for l in after["layers"] if l["kind"] == "text"][0]
    assert img_after["has_alpha"] is True
    assert txt_after["overlaps_below"] is False
    print("[PASS] test_move_text_keeps_logo_intact")


if __name__ == "__main__":
    test_layers_detects_overlap_above_logo()
    test_move_image_preserves_alpha()
    test_move_text_keeps_logo_intact()
    print("\nALL 3 LAYERS & MOVE TESTS PASSED!")
