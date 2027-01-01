# PDF Studio Pro — Implementation Plan

1. **Stage 1 — Audit & Baseline (DONE)**
   - Run all 18 baseline tests, count all 43 routes, identify BUG A (`zoom=0.25` vs `ge=0.4` HTTP 422), BUG B (image asset vs instance grouping), and missing modules.
2. **Stage 2 — Critical Bug Fixes (IN PROGRESS)**
   - Fix `render_page` zoom validation (`ge=0.1`) + resilient thumbnail rendering with loading/error states.
   - Distinguish Image Assets vs Instances in `get_page_objects()` and filter degenerate `1×1` mask entries.
3. **Stage 3 — Document Health & Preflight (`backend/document_diagnostics.py`)**
   - Build comprehensive inspector returning severity-tagged findings (`critical`, `warning`, `info`, `passed`).
   - Add `GET /api/doc/{sid}/diagnostics` endpoint.
4. **Stage 4 — Page Management (`backend/page_manager.py` or engine methods)**
   - Add Rotate, Duplicate, Delete, Insert Blank Page APIs and compact UI buttons in the Page Navigator.
5. **Stage 5 — Light / Dark Mode & Polish**
   - Add CSS theme tokens (`data-theme="light"`) and a one-click theme toggle in the top bar.
6. **Stage 6 — Automated Tests, Docs & Final Report**
   - Add `tests/test_diagnostics_and_pages.py`, `THIRD_PARTY_NOTICES.md`, `SECURITY.md`, `CHANGELOG.md`, `docs/TEST_REPORT.md`, and `docs/WORKLOG.md`.
   - Do **not** auto-push to GitHub (per Rule #14).
