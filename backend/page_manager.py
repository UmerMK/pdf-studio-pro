"""
PDF Studio Pro - Page Management Module
Provides safe page-level operations returning updated PDF bytes:
  - Rotate page (+90 / -90 / 180)
  - Duplicate page
  - Delete page (prevents deleting the last remaining page)
  - Insert blank page
  - Reorder pages
"""

from __future__ import annotations

from typing import List

import pymupdf as fitz


class PageManager:
    def rotate_page(self, pdf_bytes: bytes, page_index: int, degrees: int = 90) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            page = doc[page_index]
            page.set_rotation((page.rotation + degrees) % 360)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def duplicate_page(self, pdf_bytes: bytes, page_index: int) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            doc.copy_page(page_index, to=page_index + 1)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def delete_page(self, pdf_bytes: bytes, page_index: int) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            if len(doc) <= 1:
                raise ValueError("Cannot delete the only remaining page in the document.")
            doc.delete_page(page_index)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def insert_blank_page(
        self, pdf_bytes: bytes, after_index: int, width: float = 595.0, height: float = 842.0
    ) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            doc.new_page(pno=after_index + 1, width=width, height=height)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def reorder_pages(self, pdf_bytes: bytes, order: List[int]) -> bytes:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            if sorted(order) != list(range(len(doc))):
                raise ValueError("Invalid page order permutation.")
            doc.select(order)
            return doc.tobytes(garbage=3, deflate=True)
        finally:
            doc.close()

    def merge_pdf(self, base_bytes: bytes, other_bytes: bytes) -> bytes:
        doc_a = fitz.open(stream=base_bytes, filetype="pdf")
        doc_b = fitz.open(stream=other_bytes, filetype="pdf")
        try:
            doc_a.insert_pdf(doc_b)
            return doc_a.tobytes(garbage=3, deflate=True)
        finally:
            doc_b.close()
            doc_a.close()

    def export_range(
        self, pdf_bytes: bytes, page_indices: List[int], compress: bool = True
    ) -> bytes:
        src = fitz.open(stream=pdf_bytes, filetype="pdf")
        out = fitz.open()
        try:
            for idx in page_indices:
                if 0 <= idx < len(src):
                    out.insert_pdf(src, from_page=idx, to_page=idx)
            if len(out) == 0:
                raise ValueError("No valid pages selected for export.")
            return out.tobytes(garbage=3, deflate=compress)
        finally:
            out.close()
            src.close()
