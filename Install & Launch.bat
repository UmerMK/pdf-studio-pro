@echo off
setlocal
title PDF Studio Pro - One-Click Installer & Launcher
cd /d "%~dp0"

echo ============================================================
echo   PDF Studio Pro - Free Transparent Local PDF Editor
echo ============================================================
echo.

:: Check Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo [!] Python was not found on your computer.
    echo.
    echo Please install Python 3.10+ from:
    echo   https://www.python.org/downloads/
    echo IMPORTANT: Check the box "Add Python to PATH" during setup!
    echo.
    start "" https://www.python.org/downloads/
    pause
    exit /b 1
)

:: Install dependencies automatically only if missing
python -c "import pymupdf, fastapi, uvicorn, qrcode, PIL, cv2, numpy" >nul 2>&1
if errorlevel 1 (
    echo [1/2] Installing required packages (first time only, please wait)...
    python -m pip install --upgrade pip >nul 2>&1
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [!] Installation failed. Please check your internet connection and try again.
        pause
        exit /b 1
    )
    echo [OK] All packages installed!
    echo.
)

echo [2/2] Starting PDF Studio Pro at http://127.0.0.1:8765 ...
echo      (Keep this window open while editing. Close it to stop the app.)
echo.
cd backend
start "" http://127.0.0.1:8765
python -m uvicorn server:app --host 127.0.0.1 --port 8765
pause
