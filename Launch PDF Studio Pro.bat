@echo off
title PDF Studio Pro
cd /d "%~dp0backend"
echo Starting PDF Studio Pro at http://127.0.0.1:8765 ...
start "" http://127.0.0.1:8765
python -m uvicorn server:app --host 127.0.0.1 --port 8765
pause
