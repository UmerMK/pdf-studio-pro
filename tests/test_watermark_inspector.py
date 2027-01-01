"""
Automated tests for PDF Studio Pro - Intelligent Watermark Inspector
Covers:
  1. Ordinary PDF (zero false positives on normal body text & page numbers)
  2. Third-party promotional branding (Category A - Blue)
  3. User-created watermarks (Category B - Yellow)
  4. Official security markings (Category C - Red, protected=True)
  5. Scanned document (no erroneous deletion)
  6. PDF with QR code (preserved, not flagged as branding)
  7. Incremental update (%%EOF) revision forensics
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
from watermark_inspector import WatermarkInspector


def test_ordinary_pdf_has_zero_false_positives():
    doc = fitz.open()
    for i in range(2):
        p = doc.new_page(width=595, height=842)
        p.insert_text(fitz.Point(72, 100), f"Chapter {i+1}: Introduction to Physics", fontsize=16, fontname="helv")
        p.insert_text(fitz.Point(72, 140), "This textbook explains energy, motion, and simple machines in daily life.", fontsize=12, fontname="helv")
        p.insert_text(fitz.Point(72, 165), "Students can draft a short experiment plan in their notebook.", fontsize=12, fontname="helv")
        p.insert_text(fitz.Point(280, 815), f"Page {i+1} of 2", fontsize=10, fontname="helv")
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    assert report["counts"]["all"] == 0, f"Expected 0 false positives, got: {report['watermarks']}"
    print("[PASS] test_ordinary_pdf_has_zero_false_positives")


def test_third_party_branding_classified_blue():
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text(fitz.Point(72, 140), "Normal school document content paragraph.", fontsize=12, fontname="helv")
    p.insert_text(fitz.Point(40, 30), "Click to buy PDF-XChange Editor", fontsize=10, fontname="tiro")
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    items = [w for w in report["watermarks"] if w["category"] == "third_party_branding"]
    assert len(items) == 1
    assert items[0]["color"] == "#3b82f6"
    assert items[0]["protected"] is False
    print("[PASS] test_third_party_branding_classified_blue")


def test_user_watermark_classified_yellow():
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text(fitz.Point(72, 140), "Regular report body text.", fontsize=12, fontname="helv")
    p.insert_text(fitz.Point(250, 420), "CONFIDENTIAL", fontsize=28, fontname="helv")
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    items = [w for w in report["watermarks"] if w["category"] == "user_watermark"]
    assert len(items) == 1
    assert items[0]["color"] == "#f59e0b"
    print("[PASS] test_user_watermark_classified_yellow")


def test_official_security_protected_red():
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text(fitz.Point(72, 140), "Certificate of Completion", fontsize=20, fontname="tiro")
    p.insert_text(fitz.Point(72, 220), "Official Seal - Ministry of Education", fontsize=12, fontname="tiro")
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    sec = [w for w in report["watermarks"] if w["category"] == "official_security"]
    assert len(sec) >= 1
    assert all(w["protected"] is True and w["color"] == "#ef4444" for w in sec)
    print("[PASS] test_official_security_protected_red")


def test_scanned_pdf_safe():
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    img = Image.new("RGB", (400, 600), (245, 243, 236))
    d = ImageDraw.Draw(img)
    d.rectangle((40, 40, 360, 560), outline=(40, 40, 40), width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    p.insert_image(fitz.Rect(0, 0, 595, 842), stream=buf.getvalue())
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    assert report["counts"]["third_party_branding"] == 0
    assert report["counts"]["official_security"] == 0
    print("[PASS] test_scanned_pdf_safe")


def test_qr_code_not_misclassified_as_branding():
    eng = PDFEngine(Path(__file__).resolve().parent.parent / ".runtime_cache")
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    qr = eng.generate_qr_png("https://school.example/lesson/5", fg_color="#000000", bg_color="#ffffff", border=1)
    p.insert_image(fitz.Rect(220, 300, 340, 420), stream=qr)
    pdf_bytes = doc.tobytes()
    doc.close()

    report = WatermarkInspector().inspect(pdf_bytes)
    assert report["counts"]["third_party_branding"] == 0
    print("[PASS] test_qr_code_not_misclassified_as_branding")


def test_incremental_update_revision_forensics():
    doc = fitz.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text(fitz.Point(72, 120), "Original document body.", fontsize=12)
    tmp_path = Path(__file__).resolve().parent / "_tmp_inc.pdf"
    doc.save(str(tmp_path))
    doc.close()

    # Re-open and save incrementally (simulating a PDF editor stamping the file later!)
    doc2 = fitz.open(str(tmp_path))
    doc2[0].insert_text(fitz.Point(40, 28), "PDF-XChange Editor Demo", fontsize=9, fontname="tiro")
    doc2.save(str(tmp_path), incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
    doc2.close()

    pdf_bytes = tmp_path.read_bytes()
    tmp_path.unlink(missing_ok=True)

    report = WatermarkInspector().inspect(pdf_bytes)
    assert report["timeline"]["revision_count"] >= 2
    assert report["timeline"]["has_incremental_updates"] is True
    assert report["counts"]["third_party_branding"] == 1
    assert report["watermarks"][0]["added_later"] is True
    print("[PASS] test_incremental_update_revision_forensics")


if __name__ == "__main__":
    test_ordinary_pdf_has_zero_false_positives()
    test_third_party_branding_classified_blue()
    test_user_watermark_classified_yellow()
    test_official_security_protected_red()
    test_scanned_pdf_safe()
    test_qr_code_not_misclassified_as_branding()
    test_incremental_update_revision_forensics()
    print("\nALL 7 WATERMARK INSPECTOR TESTS PASSED!")
