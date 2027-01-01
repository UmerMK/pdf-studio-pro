#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

echo "============================================================"
echo "  PDF Studio Pro - Free Transparent Local PDF Editor"
echo "============================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[!] Python 3 was not found. Install Python 3.10+ and try again."
  exit 1
fi

if ! python3 -c "import pymupdf, fastapi, uvicorn, qrcode, PIL, cv2, numpy" >/dev/null 2>&1; then
  echo "[1/2] Installing required packages (first time only)..."
  python3 -m pip install -r requirements.txt
fi

echo "[2/2] Starting PDF Studio Pro at http://127.0.0.1:8765 ..."
cd backend
(sleep 1 && (open http://127.0.0.1:8765 2>/dev/null || xdg-open http://127.0.0.1:8765 2>/dev/null || true)) &
python3 -m uvicorn server:app --host 127.0.0.1 --port 8765
