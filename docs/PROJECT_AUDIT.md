# PDF Studio Pro — Engineering Audit

**Audit Date:** 2027-01-01  
**Repository:** `C:\Users\Hp\Desktop\PDF Studio Pro` (`https://github.com/UmerMK/pdf-studio-pro`)  
**Baseline Commit:** `8d1d6d0`  
**Stack:** Python 3.12 · PyMuPDF (MuPDF C engine) · FastAPI · Uvicorn · OpenCV · Pillow · NumPy · qrcode · HTML5/CSS3/Vanilla JS

---

## 1. Baseline Automated Test Results (Before Changes)

| Test Suite | Tests | Result |
| :--- | :---: | :---: |
| `tests/test_layers_engine.py` | 8 | **8/8 PASSED** |
| `tests/test_transparency_engine.py` | 3 | **3/3 PASSED** |
| `tests/test_watermark_inspector.py` | 7 | **7/7 PASSED** |
| **Total** | **18** | **18/18 PASSED** |

Total FastAPI routes registered: **43** (including `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, `/redoc`, `/`, `/static`, and 37 `/api/*` endpoints).

---

## 2. Confirmed Bugs

### BUG A — Broken Page Thumbnails (CONFIRMED)
- **Root Cause:** `frontend/app.js` `buildThumbnails()` requests:
  `/api/doc/{sid}/page/{p.index}/render?zoom=0.25&t=...`
  while `backend/server.py` enforces `zoom: float = Query(1.6, ge=0.4, le=4.0)`.
- **Impact:** Every single thumbnail request returns **HTTP 422**, displaying broken browser image icons in the left Page Navigator.
- **Fix:** Allow `zoom >= 0.1` in `render_page`, add `onerror` fallback placeholder in `buildThumbnails()`, and add loading state.

### BUG B — Duplicate / 1×1 Object Inspector Records (CONFIRMED)
- **Root Cause:** `get_page_objects()` deduplicates only by `(xref, round(bbox[0], 1), round(bbox[1], 1))` and does not distinguish **Image Assets** (shared underlying `xref` resource) from **Image Instances** (separate placements), nor does it guard against soft-mask / degenerate `1×1` image entries.
- **Fix:** Classify & group image occurrences cleanly (`asset_occurrences`, `is_instance`), filter degenerate `1×1` mask artifacts from visual list while keeping them accounted for in diagnostics.

### BUG C — Missing Page Management Controls
- No Rotate / Duplicate / Delete / Insert Blank Page operations exist yet in the backend or left Page Navigator.

### BUG D — Missing Document Health & Preflight Module
- `backend/document_diagnostics.py` does not exist yet to inspect missing fonts, non-embedded fonts, low-res images, empty pages, signatures, encryption, and transparency warnings in one dashboard.

### BUG E — Light / Dark Mode
- Only Dark Mode is currently implemented.

---

## 3. Security & Privacy Notes
- Server binds to `127.0.0.1:8765` (local-first).
- No external telemetry, no cloud uploads, no forced promotional watermarks.
- No API keys or secrets committed.
- **Action Required:** Create `THIRD_PARTY_NOTICES.md` noting PyMuPDF/MuPDF (AGPL-3.0 / commercial license distinction).

---

## 4. Confirmed Working Features (Preserved)
- Transparent content-stream text editing (`fill=None`, `PDF_REDACT_IMAGE_NONE`, `PDF_REDACT_LINE_ART_NONE`).
- Optional `Background Color` toggle for text edits (default: Transparent).
- Smart font detection, subset detection, 141 Windows system fonts matching, global page font replacement, `.ttf`/`.otf` upload.
- QR Studio with OpenCV auto-detection, old-color sampling, in-place `replace_image(xref)` swap, custom colors & transparency.
- Layers (Z-Order) with overlap detection (`Above Logo` / `Base Layer`), Adobe-style auto-lock (`🔒 Locked`), drag-to-move with mouse, multi-select move, and surgical overlapping image move (preserves transparent background logo `/SMask`).
- Adobe PDF-spec lossless watermark removal (`/Artifact /Subtype /Watermark BDC..EMC`, `Form XObject`, `OCG`).
- Surgical `Deep Remove` for circular scattered-letter stamps with composite evidence scoring & body text integrity restore.
- Transparency Preservation Engine with `Compare` modal (`Original | Edited | Pixel Diff` + `/SMask` validation).
- Undo / Redo (30 snapshots), `Ctrl+Z`/`Ctrl+Y`, `Ctrl+Wheel` zoom, `Prev`/`Next` page navigation, smooth flex scrollbars.
