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


def test_deep_remove_circular_scattered_stamp_keeps_same_color_logo():
    import math
    le = LayersEngine()
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # Important transparent BLUE school logo in the base layer
    logo = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(logo)
    d.ellipse((10, 10, 190, 190), fill=(25, 110, 210, 150))
    buf = io.BytesIO()
    logo.save(buf, format="PNG")
    page.insert_image(fitz.Rect(150, 200, 350, 400), stream=buf.getvalue(), overlay=False)

    # SAME-COLOR circular vector stamp ring + 10 scattered rotated letters on TOP of the logo!
    cx, cy, r = 250, 300, 58
    page.draw_circle(fitz.Point(cx, cy), r, color=(0.1, 0.43, 0.82), width=3)
    letters = "PDF-XCHANG"
    for idx, ch in enumerate(letters):
        ang = math.radians(idx * 30 - 90)
        lx = cx + r * math.cos(ang)
        ly = cy + r * math.sin(ang)
        deg = (idx * 30) % 360
        page.insert_text(
            fitz.Point(lx, ly),
            ch,
            fontsize=11,
            fontname="helv",
            color=(0.1, 0.43, 0.82),
            rotate=0,
        )
        # Also add rotated glyph via morph for circular rotation test
        p_rot = fitz.Point(lx, ly)
        mat = fitz.Matrix(deg + 20)
        page.insert_text(p_rot, ch, fontsize=10, fontname="helv", morph=(p_rot, mat))

    pdf_bytes = doc.tobytes()
    doc.close()

    # 1. Detect scattered circular stamp
    stamps = le.detect_scattered_circular_stamps(pdf_bytes, 0)
    assert len(stamps) >= 1, f"Expected scattered stamp detected, got: {stamps}"

    # 2. Deep remove stamp (ZERO rasterization!)
    stamp_box = [170, 220, 330, 380]
    cleaned, stats = le.remove_object_preserving_images_and_bg(
        pdf_bytes, 0, stamp_box, remove_scattered_text=True, remove_vector_shapes=True
    )
    assert stats["rasterized"] is False
    assert stats["images_preserved"] is True
    assert stats["chars_removed"] >= 10

    # 3. Verify underlying transparent logo is 100% INTACT and scattered letters are GONE!
    after_layers = le.get_page_layers(cleaned, 0)
    imgs = [l for l in after_layers["layers"] if l["kind"] == "image"]
    txts = [l for l in after_layers["layers"] if l["kind"] == "text"]
    assert len(imgs) == 1 and imgs[0]["has_alpha"] is True
    assert len(txts) == 0, f"Expected all scattered letters removed, got: {txts}"
    print(f"[PASS] test_deep_remove_circular_scattered_stamp_keeps_same_color_logo (removed {stats['chars_removed']} chars, logo preserved!)")


def test_surgical_remove_preserves_real_body_text_inside_stamp_box():
    import math
    le = LayersEngine()
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # Real black textbook sentence RIGHT INSIDE the stamp zone!
    page.insert_text(fitz.Point(180, 300), "Important Textbook Formula E = mc2", fontsize=11, fontname="helv", color=(0.05, 0.05, 0.05))

    # Red circular watermark stamp with rotated scattered letters directly over that sentence!
    cx, cy, r = 250, 300, 58
    page.draw_circle(fitz.Point(cx, cy), r, color=(0.8, 0.1, 0.1), width=2)
    for idx, ch in enumerate("DEMO-TRIAL"):
        ang = math.radians(idx * 30 - 90)
        p_rot = fitz.Point(cx + r * math.cos(ang), cy + r * math.sin(ang))
        mat = fitz.Matrix((idx * 30) + 15)
        page.insert_text(p_rot, ch, fontsize=10, fontname="helv", color=(0.8, 0.1, 0.1), morph=(p_rot, mat))

    pdf_bytes = doc.tobytes()
    doc.close()

    cleaned, stats = le.remove_object_preserving_images_and_bg(
        pdf_bytes, 0, [170, 220, 360, 380], remove_scattered_text=True, remove_vector_shapes=True, preserve_body_text=True
    )
    assert stats["body_spans_preserved"] >= 1
    assert stats["chars_removed"] >= 10

    d2 = fitz.open(stream=cleaned, filetype="pdf")
    remaining_text = d2[0].get_text()
    d2.close()
    assert "Important Textbook Formula E = mc2" in remaining_text, f"Real text was wrongly deleted! Got: {remaining_text}"
    print(f"[PASS] test_surgical_remove_preserves_real_body_text_inside_stamp_box (preserved {stats['body_spans_preserved']} real span(s), removed {stats['chars_removed']} stamp char(s)!)")


def test_yellow_on_yellow_and_multi_spot_removal():
    le = LayersEngine()
    doc = fitz.open()
    yellow = (0.95, 0.78, 0.1)
    for i in range(2):
        p = doc.new_page(width=595, height=842)
        # Long legitimate YELLOW paragraph — must NOT be deleted just because color is yellow!
        p.insert_text(
            fitz.Point(72, 200),
            "This is a long legitimate yellow textbook paragraph explaining solar energy and light.",
            fontsize=11, fontname="helv", color=yellow,
        )
        # Repeated watermark in 2 corners per page (4 total across 2 pages!)
        p.insert_text(fitz.Point(40, 30), "TRIAL STAMP", fontsize=10, fontname="helv", color=yellow)
        p.insert_text(fitz.Point(480, 820), "TRIAL STAMP", fontsize=10, fontname="helv", color=yellow)

    pdf_bytes = doc.tobytes()
    doc.close()

    # 1. Deep remove on page 0 covering the paragraph + top stamp: paragraph MUST survive!
    cleaned, _ = le.remove_object_preserving_images_and_bg(
        pdf_bytes, 0, [30, 15, 520, 220], remove_scattered_text=True, remove_vector_shapes=False, preserve_body_text=True
    )
    d1 = fitz.open(stream=cleaned, filetype="pdf")
    p0_txt = d1[0].get_text()
    d1.close()
    assert "long legitimate yellow textbook paragraph" in p0_txt
    assert "TRIAL STAMP" not in p0_txt.split("\n")[0]

    # 2. Multi-spot / cross-page similarity matcher finds & removes ALL 4 copies!
    out_all, stats = le.find_and_remove_similar_watermarks(
        pdf_bytes, sample_text="TRIAL STAMP", remove=True
    )
    assert stats["match_count"] == 4 and stats["page_count"] == 2 and stats["removed"] == 4
    d2 = fitz.open(stream=out_all, filetype="pdf")
    for p in d2:
        t = p.get_text()
        assert "TRIAL STAMP" not in t
        assert "long legitimate yellow textbook paragraph" in t
    d2.close()
    print("[PASS] test_yellow_on_yellow_and_multi_spot_removal")


def test_adobe_spec_artifact_watermark_lossless_removal():
    le = LayersEngine()
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text(fitz.Point(72, 200), "Real Original Textbook Content", fontsize=14, fontname="helv")

    c_xref = page.get_contents()[0]
    orig_stream = doc.xref_stream(c_xref)
    wm_block = b"\n/Artifact << /Type /Pagination /Subtype /Watermark >> BDC\nBT /F1 24 Tf 100 400 Td (ADOBE WATERMARK) Tj ET\nEMC\n"
    doc.update_stream(c_xref, orig_stream + wm_block)
    pdf_bytes = doc.tobytes()
    doc.close()

    cleaned, stats = le.remove_adobe_spec_watermarks(pdf_bytes)
    assert stats["artifacts_removed"] == 1
    assert stats["total_removed"] >= 1

    d2 = fitz.open(stream=cleaned, filetype="pdf")
    txt = d2[0].get_text()
    d2.close()
    assert "ADOBE WATERMARK" not in txt
    assert "Real Original Textbook Content" in txt
    print(f"[PASS] test_adobe_spec_artifact_watermark_lossless_removal ({stats})")


def test_move_overlapping_image_never_deletes_transparent_bg_logo():
    le = LayersEngine()
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)

    # 1. Base layer: Transparent blue background logo
    bg_logo = Image.new("RGBA", (220, 220), (0, 0, 0, 0))
    d1 = ImageDraw.Draw(bg_logo)
    d1.ellipse((10, 10, 210, 210), fill=(30, 120, 210, 130))
    b1 = io.BytesIO()
    bg_logo.save(b1, format="PNG")
    page.insert_image(fitz.Rect(150, 200, 370, 420), stream=b1.getvalue(), overlay=False)

    # 2. Top layer: Small red stamp image placed DIRECTLY ON TOP of the background logo!
    top_img = Image.new("RGBA", (80, 80), (0, 0, 0, 0))
    d2 = ImageDraw.Draw(top_img)
    d2.rectangle((5, 5, 75, 75), fill=(220, 40, 40, 220))
    b2 = io.BytesIO()
    top_img.save(b2, format="PNG")
    page.insert_image(fitz.Rect(220, 260, 300, 340), stream=b2.getvalue(), overlay=True)

    pdf_bytes = doc.tobytes()
    doc.close()

    before = [l for l in le.get_page_layers(pdf_bytes, 0)["layers"] if l["kind"] == "image"]
    assert len(before) == 2
    # Smaller/top image is the red stamp
    top_layer = min(before, key=lambda l: (l["bbox"][2] - l["bbox"][0]) * (l["bbox"][3] - l["bbox"][1]))
    x0, y0, x1, y1 = top_layer["bbox"]

    moved = le.move_image_layer(
        pdf_bytes, 0, top_layer["xref"], top_layer["bbox"], [x0 + 180, y0, x1 + 180, y1]
    )
    after = [l for l in le.get_page_layers(moved, 0)["layers"] if l["kind"] == "image"]
    assert len(after) == 2, f"Background logo DISAPPEARED when moving top image! Remaining: {len(after)}"
    assert all(im["has_alpha"] is True for im in after), "Alpha transparency was lost!"
    print("[PASS] test_move_overlapping_image_never_deletes_transparent_bg_logo")


if __name__ == "__main__":
    test_layers_detects_overlap_above_logo()
    test_move_image_preserves_alpha()
    test_move_text_keeps_logo_intact()
    test_deep_remove_circular_scattered_stamp_keeps_same_color_logo()
    test_surgical_remove_preserves_real_body_text_inside_stamp_box()
    test_yellow_on_yellow_and_multi_spot_removal()
    test_adobe_spec_artifact_watermark_lossless_removal()
    test_move_overlapping_image_never_deletes_transparent_bg_logo()
    print("\nALL 8 LAYERS & MOVE TESTS PASSED!")
