"""
PDF Studio Pro - FastAPI Web Server
Serves the interactive HTML/Canvas editor and all PDF manipulation APIs.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from document_diagnostics import DocumentDiagnostics
from layers_engine import LayersEngine
from page_manager import PageManager
from pdf_engine import PDFEngine
from transparency_engine import TransparencyEngine
from watermark_inspector import WatermarkInspector

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
TEMP_DIR = BASE_DIR / ".runtime_cache"

app = FastAPI(title="PDF Studio Pro", version="2.4.0")
engine = PDFEngine(temp_dir=TEMP_DIR)
wm_inspector = WatermarkInspector()
transparency_engine = TransparencyEngine()
layers_engine = LayersEngine()
diagnostics_engine = DocumentDiagnostics()
page_manager = PageManager()


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class EditTextReq(BaseModel):
    page_index: int
    bbox: List[float]
    origin: List[float]
    new_text: str
    font_id: str
    font_size: float
    color_hex: str = "#000000"
    remove_mode: str = "transparent"  # "transparent" | "solid"
    bg_fill_hex: Optional[str] = None


class AddTextReq(BaseModel):
    page_index: int
    x: float
    y: float
    text: str
    font_id: str = "base14:helv"
    font_size: float = 14.0
    color_hex: str = "#000000"


class ReplaceFontReq(BaseModel):
    page_index: int
    target_clean_font: str
    replacement_font_id: str


class QRReq(BaseModel):
    page_index: int
    data: str
    bbox: List[float]
    fg_color: str = "#000000"
    bg_color: str = "#ffffff"
    transparent_bg: bool = True
    replace_existing: bool = False
    ec_level: str = "M"
    border: int = 0


class QRPreviewReq(BaseModel):
    data: str
    fg_color: str = "#000000"
    bg_color: str = "#ffffff"
    transparent_bg: bool = True
    ec_level: str = "M"
    border: int = 0


class DeleteImageReq(BaseModel):
    page_index: int
    xref: int
    bbox: Optional[List[float]] = None


class SmartEraseReq(BaseModel):
    page_index: int
    bbox: List[float]
    mode: str = "inpaint"  # "inpaint" | "transparent"


class RegionColorsReq(BaseModel):
    page_index: int
    bbox: List[float]


class RemoveBgReq(BaseModel):
    page_index: int
    xref: int
    tolerance: int = 32


class RemoveWatermarkReq(BaseModel):
    kind: str  # "annot" | "text" | "image"
    value: str = ""
    category: str = "unknown"
    scope: str = "all"  # "all" | "page"
    page_index: int = 0
    xref: Optional[int] = None
    bbox: Optional[List[float]] = None
    annot_type: Optional[str] = None
    case_sensitive: bool = False
    user_confirmed_permission: bool = False


class RemoveVerifiedBrandingReq(BaseModel):
    user_confirmed_permission: bool = False


class MoveImageReq(BaseModel):
    page_index: int
    xref: int
    old_bbox: List[float]
    dx: float = 0.0
    dy: float = 0.0


class MoveTextReq(BaseModel):
    page_index: int
    old_bbox: List[float]
    origin: List[float]
    text: str
    font: str = ""
    font_size: float = 12.0
    color_hex: str = "#000000"
    dx: float = 0.0
    dy: float = 0.0


class DeepRemoveStampReq(BaseModel):
    page_index: int
    bbox: List[float]
    remove_scattered_text: bool = True
    remove_vector_shapes: bool = True


class PageOpReq(BaseModel):
    page_index: int
    degrees: int = 90


class ReorderPagesReq(BaseModel):
    order: List[int]


class SimilarWatermarksReq(BaseModel):
    sample_text: str = ""
    sample_font: str = ""
    sample_size: float = 0.0
    sample_color_hex: str = ""
    rotated_only: bool = False
    remove: bool = False


# ---------------------------------------------------------------------------
# Static Frontend
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# ---------------------------------------------------------------------------
# PDF Session & Inspection APIs
# ---------------------------------------------------------------------------

@app.post("/api/upload")
async def upload_pdf(file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a valid .pdf file.")
    data = await file.read()
    if not data:
        raise HTTPException(400, "Uploaded file is empty.")
    try:
        session = engine.create_session(file.filename, data)
        return engine.get_document_info(session.session_id)
    except Exception as exc:
        raise HTTPException(400, f"Could not open PDF: {exc}")


@app.get("/api/doc/{sid}/info")
def doc_info(sid: str):
    try:
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")


@app.get("/api/doc/{sid}/page/{page_index}/render")
def render_page(sid: str, page_index: int, zoom: float = Query(1.6, ge=0.1, le=4.0)):
    try:
        png_bytes, _, _ = engine.render_page_png(sid, page_index, zoom=zoom)
        return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})
    except KeyError:
        raise HTTPException(404, "Session not found")
    except IndexError:
        raise HTTPException(400, "Page index out of range")


@app.get("/api/doc/{sid}/page/{page_index}/spans")
def page_spans(sid: str, page_index: int):
    try:
        return engine.get_page_spans_and_fonts(sid, page_index)
    except KeyError:
        raise HTTPException(404, "Session not found")


@app.get("/api/doc/{sid}/fonts")
def list_fonts(sid: str):
    try:
        session = engine.get_session(sid)
        custom = list(session.custom_fonts.values())
        return {"fonts": custom + engine.system_fonts}
    except KeyError:
        raise HTTPException(404, "Session not found")


@app.post("/api/doc/{sid}/fonts/upload")
async def upload_custom_font(sid: str, file: UploadFile = File(...)):
    if not file.filename.lower().endswith((".ttf", ".otf")):
        raise HTTPException(400, "Only .ttf and .otf font files are supported.")
    data = await file.read()
    try:
        return engine.register_custom_font(sid, file.filename, data)
    except KeyError:
        raise HTTPException(404, "Session not found")


# ---------------------------------------------------------------------------
# Editing APIs (Transparent Content-Stream!)
# ---------------------------------------------------------------------------

@app.post("/api/doc/{sid}/edit-text")
def edit_text(sid: str, req: EditTextReq):
    try:
        return engine.edit_text_transparent(
            sid=sid,
            page_index=req.page_index,
            bbox=req.bbox,
            origin=req.origin,
            new_text=req.new_text,
            font_id=req.font_id,
            font_size=req.font_size,
            color_hex=req.color_hex,
            remove_mode=req.remove_mode,
            bg_fill_hex=req.bg_fill_hex,
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Text edit failed: {exc}")


@app.post("/api/doc/{sid}/add-text")
def add_text(sid: str, req: AddTextReq):
    try:
        return engine.add_text(
            sid=sid,
            page_index=req.page_index,
            x=req.x,
            y=req.y,
            text=req.text,
            font_id=req.font_id,
            font_size=req.font_size,
            color_hex=req.color_hex,
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Add text failed: {exc}")


@app.post("/api/doc/{sid}/replace-font")
def replace_font(sid: str, req: ReplaceFontReq):
    try:
        return engine.replace_font_on_page(
            sid=sid,
            page_index=req.page_index,
            target_clean_font=req.target_clean_font,
            replacement_font_id=req.replacement_font_id,
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Font replacement failed: {exc}")


# ---------------------------------------------------------------------------
# QR Code Detection, Recoloring & Placement APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/page/{page_index}/qr-detect")
def qr_detect(sid: str, page_index: int):
    try:
        return {"qr_codes": engine.detect_qr_codes(sid, page_index)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"QR detection failed: {exc}")


@app.post("/api/qr/preview")
def qr_preview(req: QRPreviewReq):
    if not req.data.strip():
        raise HTTPException(400, "QR data cannot be empty.")
    png = engine.generate_qr_png(
        data=req.data,
        fg_color=req.fg_color,
        bg_color=req.bg_color,
        transparent_bg=req.transparent_bg,
        ec_level=req.ec_level,
        border=req.border,
        size_px=280,
    )
    return {"data_url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}


@app.post("/api/doc/{sid}/qr-apply")
def qr_apply(sid: str, req: QRReq):
    try:
        return engine.place_or_replace_qr(
            sid=sid,
            page_index=req.page_index,
            data=req.data,
            bbox=req.bbox,
            fg_color=req.fg_color,
            bg_color=req.bg_color,
            transparent_bg=req.transparent_bg,
            replace_existing=req.replace_existing,
            ec_level=req.ec_level,
            border=req.border,
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"QR apply failed: {exc}")


# ---------------------------------------------------------------------------
# Full Image Inspector & Editor APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/page/{page_index}/images")
def list_page_images(sid: str, page_index: int):
    try:
        return {"images": engine.get_page_images(sid, page_index)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Image scan failed: {exc}")


@app.get("/api/doc/{sid}/image/{xref}/download")
def download_image(sid: str, xref: int):
    try:
        raw, ext = engine.extract_image_bytes(sid, xref)
        media = f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}"
        return Response(
            content=raw,
            media_type=media,
            headers={"Content-Disposition": f'attachment; filename="pdf_image_{xref}.{ext}"'},
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Could not extract image: {exc}")


@app.post("/api/doc/{sid}/replace-image")
async def replace_image(
    sid: str,
    page_index: int = Query(...),
    xref: int = Query(...),
    file: UploadFile = File(...),
):
    data = await file.read()
    try:
        return engine.replace_page_image(sid, page_index, xref, data)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Image replace failed: {exc}")


@app.post("/api/doc/{sid}/delete-image")
def delete_image(sid: str, req: DeleteImageReq):
    try:
        return engine.delete_page_image(sid, req.page_index, req.xref, req.bbox)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Image delete failed: {exc}")


# ---------------------------------------------------------------------------
# Smart Object Decomposition, Inpainting & Region APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/page/{page_index}/objects")
def list_page_objects(sid: str, page_index: int):
    try:
        return engine.get_page_objects(sid, page_index)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Object scan failed: {exc}")


@app.post("/api/doc/{sid}/remove-white-bg")
def remove_white_bg(sid: str, req: RemoveBgReq):
    try:
        return engine.remove_white_background_from_image(sid, req.page_index, req.xref, req.tolerance)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Remove background failed: {exc}")


@app.post("/api/doc/{sid}/smart-erase")
def smart_erase(sid: str, req: SmartEraseReq):
    try:
        return engine.smart_erase_region(sid, req.page_index, req.bbox, req.mode)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Smart erase failed: {exc}")


@app.post("/api/doc/{sid}/region-colors")
def region_colors(sid: str, req: RegionColorsReq):
    try:
        return engine.sample_region_colors(sid, req.page_index, req.bbox)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Color sample failed: {exc}")


@app.get("/api/doc/{sid}/page/{page_index}/region-export")
def region_export(
    sid: str,
    page_index: int,
    x0: float = Query(...),
    y0: float = Query(...),
    x1: float = Query(...),
    y1: float = Query(...),
):
    try:
        png = engine.export_region_png(sid, page_index, [x0, y0, x1, y1], zoom=3.0)
        return Response(
            content=png,
            media_type="image/png",
            headers={"Content-Disposition": 'attachment; filename="pdf_region_crop.png"'},
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Region export failed: {exc}")


# ---------------------------------------------------------------------------
# Smart Watermark & Editor Stamp Cleaner APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/watermarks/detect")
def watermarks_detect(sid: str):
    try:
        session = engine.get_session(sid)
        return wm_inspector.inspect(session.doc_bytes)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Watermark inspection failed: {exc}")


@app.post("/api/doc/{sid}/watermarks/remove")
def watermarks_remove(sid: str, req: RemoveWatermarkReq):
    if not req.user_confirmed_permission:
        raise HTTPException(403, "Please confirm you own this document or have permission to edit it.")
    if req.category == "official_security" or req.kind == "signature":
        raise HTTPException(
            403,
            "Protected official security marking or digital signature cannot be removed automatically.",
        )
    try:
        return engine.remove_watermark(
            sid=sid,
            kind=req.kind,
            value=req.value,
            scope=req.scope,
            page_index=req.page_index,
            xref=req.xref,
            bbox=req.bbox,
            annot_type=req.annot_type,
            case_sensitive=req.case_sensitive,
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Watermark removal failed: {exc}")


@app.post("/api/doc/{sid}/watermarks/remove-verified-branding")
def watermarks_remove_verified(sid: str, req: RemoveVerifiedBrandingReq):
    if not req.user_confirmed_permission:
        raise HTTPException(403, "Please confirm you own this document or have permission to edit it.")
    try:
        session = engine.get_session(sid)
        report = wm_inspector.inspect(session.doc_bytes)
        targets = [w for w in report["watermarks"] if w["category"] == "third_party_branding"]
        seen = set()
        total_removed = 0
        for w in targets:
            key = (w["kind"], w["value"], w["page_index"])
            if key in seen:
                continue
            seen.add(key)
            res = engine.remove_watermark(
                sid=sid,
                kind=w["kind"],
                value=w["value"],
                scope="page",
                page_index=w["page_index"],
                xref=w.get("xref"),
                bbox=w.get("bbox"),
                annot_type=w.get("annot_type"),
            )
            total_removed += res["removed"]
        return {"removed": total_removed, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Verified branding removal failed: {exc}")


# ---------------------------------------------------------------------------
# Layers (Z-Order) & Move Object APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/page/{page_index}/layers")
def get_layers(sid: str, page_index: int):
    try:
        session = engine.get_session(sid)
        return layers_engine.get_page_layers(session.doc_bytes, page_index)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Layers scan failed: {exc}")


@app.post("/api/doc/{sid}/layers/move-image")
def move_image(sid: str, req: MoveImageReq):
    try:
        session = engine.get_session(sid)
        x0, y0, x1, y1 = req.old_bbox
        new_bbox = [x0 + req.dx, y0 + req.dy, x1 + req.dx, y1 + req.dy]
        new_bytes = layers_engine.move_image_layer(
            session.doc_bytes, req.page_index, req.xref, req.old_bbox, new_bbox
        )
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Move image failed: {exc}")


@app.post("/api/doc/{sid}/layers/move-text")
def move_text(sid: str, req: MoveTextReq):
    try:
        session = engine.get_session(sid)
        match = engine.match_best_font(req.font, 0, session)
        fontname, fontfile = engine.resolve_font_for_insert(match["id"], session)
        new_bytes = layers_engine.move_text_layer(
            session.doc_bytes,
            req.page_index,
            req.old_bbox,
            req.text,
            fontname,
            fontfile,
            req.font_size,
            req.color_hex,
            req.origin[0] + req.dx,
            req.origin[1] + req.dy,
        )
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Move text failed: {exc}")


@app.get("/api/doc/{sid}/page/{page_index}/scattered-stamps")
def get_scattered_stamps(sid: str, page_index: int):
    try:
        session = engine.get_session(sid)
        return {"stamps": layers_engine.detect_scattered_circular_stamps(session.doc_bytes, page_index)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Scattered stamp scan failed: {exc}")


@app.post("/api/doc/{sid}/layers/deep-remove-stamp")
def deep_remove_stamp(sid: str, req: DeepRemoveStampReq):
    """
    Remove a circular/scattered-letter stamp and its vector ring at the TRUE PDF object level.
    ZERO rasterization: keeps background colors and underlying logos 100% untouched even if colors match!
    """
    try:
        session = engine.get_session(sid)
        new_bytes, stats = layers_engine.remove_object_preserving_images_and_bg(
            session.doc_bytes,
            req.page_index,
            req.bbox,
            remove_scattered_text=req.remove_scattered_text,
            remove_vector_shapes=req.remove_vector_shapes,
        )
        session.push_state(new_bytes)
        return {"stats": stats, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Deep stamp remove failed: {exc}")


@app.post("/api/doc/{sid}/layers/remove-similar-watermarks")
def remove_similar_watermarks(sid: str, req: SimilarWatermarksReq):
    try:
        session = engine.get_session(sid)
        new_bytes, stats = layers_engine.find_and_remove_similar_watermarks(
            session.doc_bytes,
            sample_text=req.sample_text,
            sample_font=req.sample_font,
            sample_size=req.sample_size,
            sample_color_hex=req.sample_color_hex,
            rotated_only=req.rotated_only,
            remove=req.remove,
        )
        if req.remove and stats["removed"] > 0:
            session.push_state(new_bytes)
        return {"stats": stats, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Similar watermark match failed: {exc}")


@app.post("/api/doc/{sid}/watermarks/remove-adobe-spec")
def remove_adobe_spec_watermarks(sid: str):
    """Industry-standard lossless removal: /Artifact /Subtype /Watermark BDC..EMC, Form XObjects, OCGs."""
    try:
        session = engine.get_session(sid)
        new_bytes, stats = layers_engine.remove_adobe_spec_watermarks(session.doc_bytes)
        if stats["total_removed"] > 0:
            session.push_state(new_bytes)
        return {"stats": stats, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"PDF-spec watermark removal failed: {exc}")


# ---------------------------------------------------------------------------
# Transparency Preservation Diagnostics, Side-by-Side Compare & Validation
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/transparency/diagnostics")
def transparency_diagnostics(sid: str):
    try:
        session = engine.get_session(sid)
        original_bytes = session.history[0] if session.history else session.doc_bytes
        return transparency_engine.validate_preservation(original_bytes, session.doc_bytes)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Transparency diagnostics failed: {exc}")


@app.get("/api/doc/{sid}/page/{page_index}/compare")
def transparency_compare(sid: str, page_index: int, zoom: float = Query(1.1, ge=0.5, le=2.5)):
    try:
        session = engine.get_session(sid)
        original_bytes = session.history[0] if session.history else session.doc_bytes
        return transparency_engine.compare_page(original_bytes, session.doc_bytes, page_index, zoom=zoom)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Comparison failed: {exc}")


# ---------------------------------------------------------------------------
# Document Health & Preflight Diagnostics + Page Management APIs
# ---------------------------------------------------------------------------

@app.get("/api/doc/{sid}/diagnostics")
def document_diagnostics(sid: str):
    try:
        session = engine.get_session(sid)
        return diagnostics_engine.analyze(session.doc_bytes)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Diagnostics failed: {exc}")


@app.post("/api/doc/{sid}/pages/rotate")
def page_rotate(sid: str, req: PageOpReq):
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.rotate_page(session.doc_bytes, req.page_index, req.degrees)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Rotate failed: {exc}")


@app.post("/api/doc/{sid}/pages/duplicate")
def page_duplicate(sid: str, req: PageOpReq):
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.duplicate_page(session.doc_bytes, req.page_index)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Duplicate failed: {exc}")


@app.post("/api/doc/{sid}/pages/delete")
def page_delete(sid: str, req: PageOpReq):
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.delete_page(session.doc_bytes, req.page_index)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Delete failed: {exc}")


@app.post("/api/doc/{sid}/pages/add-blank")
def page_add_blank(sid: str, req: PageOpReq):
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.insert_blank_page(session.doc_bytes, req.page_index)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Insert blank page failed: {exc}")


@app.post("/api/doc/{sid}/pages/reorder")
def page_reorder(sid: str, req: ReorderPagesReq):
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.reorder_pages(session.doc_bytes, req.order)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Reorder failed: {exc}")


@app.post("/api/doc/{sid}/pages/merge")
async def page_merge(sid: str, file: UploadFile = File(...)):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Please upload a valid .pdf file to merge.")
    data = await file.read()
    try:
        session = engine.get_session(sid)
        new_bytes = page_manager.merge_pdf(session.doc_bytes, data)
        session.push_state(new_bytes)
        return engine.get_document_info(sid)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Merge failed: {exc}")


@app.get("/api/doc/{sid}/export-custom")
def export_custom(
    sid: str,
    pages: str = Query(""),
    filename: str = Query(""),
    compress: bool = Query(True),
):
    """Export full PDF or custom page range (e.g. '1-2,4') with optional deflate compression."""
    try:
        session = engine.get_session(sid)
        info = engine.get_document_info(sid)
        total = info["page_count"]

        if not pages.strip():
            indices = list(range(total))
        else:
            indices = []
            for part in pages.split(","):
                part = part.strip()
                if not part:
                    continue
                if "-" in part:
                    a, b = part.split("-", 1)
                    start = max(1, int(a.strip()))
                    end = min(total, int(b.strip()))
                    indices.extend(range(start - 1, end))
                else:
                    idx = int(part) - 1
                    if 0 <= idx < total:
                        indices.append(idx)
            # deduplicate preserving order
            seen = set()
            indices = [i for i in indices if not (i in seen or seen.add(i))]

        out_bytes = page_manager.export_range(session.doc_bytes, indices, compress=compress)
        out_name = filename.strip() or (
            session.filename[:-4] + "_edited.pdf"
            if session.filename.lower().endswith(".pdf")
            else session.filename + "_edited.pdf"
        )
        if not out_name.lower().endswith(".pdf"):
            out_name += ".pdf"
        out_name = "".join(c for c in out_name if c.isalnum() or c in " ._-()") or "edited.pdf"
        return Response(
            content=out_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(400, f"Custom export failed: {exc}")


# ---------------------------------------------------------------------------
# Image Overlay, Undo/Redo & Download APIs
# ---------------------------------------------------------------------------

@app.post("/api/doc/{sid}/add-image")
async def add_image(
    sid: str,
    page_index: int = Query(...),
    x0: float = Query(...),
    y0: float = Query(...),
    x1: float = Query(...),
    y1: float = Query(...),
    file: UploadFile = File(...),
):
    data = await file.read()
    try:
        return engine.add_image(sid, page_index, [x0, y0, x1, y1], data)
    except KeyError:
        raise HTTPException(404, "Session not found")
    except Exception as exc:
        raise HTTPException(500, f"Image insert failed: {exc}")


@app.post("/api/doc/{sid}/undo")
def undo(sid: str):
    try:
        session = engine.get_session(sid)
        changed = session.undo()
        return {"changed": changed, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")


@app.post("/api/doc/{sid}/redo")
def redo(sid: str):
    try:
        session = engine.get_session(sid)
        changed = session.redo()
        return {"changed": changed, "info": engine.get_document_info(sid)}
    except KeyError:
        raise HTTPException(404, "Session not found")


@app.get("/api/doc/{sid}/download")
def download(sid: str):
    try:
        session = engine.get_session(sid)
        out_name = session.filename
        if out_name.lower().endswith(".pdf"):
            out_name = out_name[:-4] + "_edited.pdf"
        else:
            out_name = out_name + "_edited.pdf"
        return Response(
            content=session.doc_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{out_name}"'},
        )
    except KeyError:
        raise HTTPException(404, "Session not found")
