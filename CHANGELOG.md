# Changelog

## v2.4.0 (2027-01-01)
- **Fixed BUG A:** Page thumbnails returned HTTP 422 (`zoom=0.25` vs `ge=0.4`). Lowered render min zoom to `0.1` and added loading/error fallback placeholders.
- **Fixed BUG B:** Object Inspector now tracks `asset_occurrences` per `xref` and filters degenerate `1×1` / `2×2` mask artifacts.
- **Added `backend/document_diagnostics.py`:** Document Health & Preflight inspector (`critical` / `warning` / `info` / `passed`) + `GET /api/doc/{sid}/diagnostics`.
- **Added `backend/page_manager.py`:** Rotate, Duplicate, Insert Blank Page, Delete, and Reorder APIs + Page Navigator toolbar buttons.
- **Added Light / Dark Mode** theme toggle in the top bar.
- **Added docs:** `docs/PROJECT_AUDIT.md`, `docs/IMPLEMENTATION_PLAN.md`, `docs/TEST_REPORT.md`, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `CHANGELOG.md`.
