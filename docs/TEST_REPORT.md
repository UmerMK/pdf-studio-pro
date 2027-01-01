# PDF Studio Pro — Test Report

**Date:** 2027-01-01  
**Total FastAPI Routes:** 51  
**Automated Tests Executed:** 22  
**Passed:** 22  
**Failed:** 0  

| Test Suite | Passed | Failed |
| :--- | :---: | :---: |
| `tests/test_layers_engine.py` | 8 | 0 |
| `tests/test_transparency_engine.py` | 3 | 0 |
| `tests/test_watermark_inspector.py` | 7 | 0 |
| `tests/test_diagnostics_and_pages.py` | 4 | 0 |
| **Total** | **22** | **0** |

## Confirmed Verified Features
- Document Health & Preflight Dashboard (`GET /api/doc/{sid}/diagnostics` + UI modal).
- Export Center (`GET /api/doc/{sid}/export-custom` — custom filename, page range, deflate compression, preflight warning).
- Multi-file PDF Merge (`POST /api/doc/{sid}/pages/merge`).
- Drag-and-drop page reordering in the Page Navigator.
- Thumbnail zoom bug fixed (`ge=0.1`).
- Overlapping image move preserves transparent background logo `/SMask`.
