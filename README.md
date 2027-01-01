# PDF Studio Pro — Free Open-Source Transparent PDF Editor (No Watermark)

**Edit PDF text over logos with zero white boxes. Fix missing fonts without glitching. Replace QR codes keeping their original color. Smart-erase stamps & objects inside scanned PDFs — 100% free, local, private, and watermark-free.**

> Looking for a **free, open-source alternative to PDF-XChange Editor, PDF Guru, Adobe Acrobat, or paid online PDF editors**? PDF Studio Pro uses the **MuPDF C engine (`PyMuPDF`)** for true content-stream editing — right inside your browser, with zero uploads to any cloud server and zero watermarks.

---

## Why This Exists (What Makes It Different)

Most free PDF editors fail on real-world textbooks, certificates, and forms because they either:
- **Paint an opaque white box** over edited text (destroying background school logos, watermarks, and gradients), or
- **Convert PDFs into broken layouts** where embedded/subsetted fonts glitch and overlap, or
- **Add giant watermarks** unless you pay expensive subscriptions.

| Feature | Basic Free Editors | Paid Editors (Watermarked Free Tier) | **PDF Studio Pro** |
| :--- | :---: | :---: | :---: |
| Edit text **without white box** (preserve logos/watermarks) | ❌ | ✅ | ✅ **True `fill=None` content-stream** |
| Detect real PDF font + subsetting + auto-match system fonts | ❌ Glitches | ✅ | ✅ **140+ local fonts + `.ttf`/`.otf` upload** |
| **Replace QR code** in-place & **keep exact original color** | ❌ | ❌ | ✅ **Auto-detect + exact color sampling** |
| Inspect **Images, Vectors & Objects Inside Pictures** | ❌ | Partial | ✅ **Unified 3-layer Object Scanner** |
| **Smart Erase** (reconstruct background behind stamps/logos) | ❌ | ❌ | ✅ **OpenCV Telea Inpainting** |
| One-click **Remove White Background** from logos in PDF | ❌ | ❌ | ✅ **Real PDF alpha `smask`** |
| **100% Free, Open Source, Local & No Watermark** | ✅ | ❌ | ✅ **MIT License · Runs Offline** |

---

## Features at a Glance

- **Transparent Text Editing (`Edit Text` & `Add Text`)** — Removes *only* the old text operators (`PDF_REDACT_TEXT_REMOVE` with `fill=None`), leaving background logos, watermarks, gradients, and vector graphics 100% untouched. Click any blank space or press `Esc` to cancel cleanly.
- **Smart Font Inspector (`Fonts` Tab)** — Shows every font on the page, whether it is embedded or subsetted, auto-matches the closest installed system font, replaces a font across an entire page in one click, and supports uploading your own `.ttf` / `.otf` font files.
- **QR Studio (`QR` Tab)** — Auto-detects existing QR codes, decodes their content, **automatically extracts the original foreground & background colors**, and replaces them **in-place** inside the exact original image frame (`page.replace_image`) with zero leftover edge lines. Create new QR codes with transparent backgrounds and custom colors.
- **Smart Object Decomposition (`Objects` Tab)** — Automatically separates every page into:
  - **Images** (classified as `QR Code`, `Logo / Transparent`, `Logo / Graphic`, `Photo / Image`, or `Full-Page Image`)
  - **Vectors** (clustered emblems, icons, banners, and vector shapes)
  - **Inside Pic** (contour-detected sub-objects *inside* flattened scans or posters!)
- **Custom `Region` Drag-to-Select Tool** — Drag a box around *anything* on the PDF to **Smart Erase** (OpenCV inpainting), **Transparent Cut**, **Replace with QR** (auto-samples colors!), or **Save 3× PNG Crop**.
- **Full Multi-Step Undo / Redo** (`Ctrl+Z` / `Ctrl+Y`) and one-click **Export PDF**.
- **100% Private** — Runs locally on `127.0.0.1:8765`. Your files never leave your computer.

---

## Easy One-Click Setup (No Coding Needed!)

### Windows
1. Click the green **Code** button on GitHub → **Download ZIP** → extract the folder.
2. Double-click **`Install & Launch.bat`**.
   - First time only: it automatically installs the required Python packages (if Python isn't installed yet, it opens the official download page for you — just check **"Add Python to PATH"**).
3. Your browser opens automatically at `http://127.0.0.1:8765`.
4. Drag & drop any PDF (or test with the included `Sample_Textbook.pdf`).

### macOS / Linux
```bash
chmod +x start.sh
./start.sh
```

### Manual Run (Developers)
```bash
pip install -r requirements.txt
cd backend
python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

---

## Tech Stack
- **PDF Engine:** [PyMuPDF](https://pymupdf.readthedocs.io/) (MuPDF C library)
- **Backend:** FastAPI + Uvicorn
- **Computer Vision & QR:** OpenCV (`cv2`), Pillow, `qrcode`, NumPy
- **Frontend:** Vanilla HTML5, CSS3, JavaScript (zero heavy build steps!)

---

## Recommended GitHub Repository Metadata

To help people immediately find this tool when searching:
- **Repository Name:** `pdf-studio-pro` *(or `transparent-pdf-editor`)*
- **Short Description:** `Free, open-source, local PDF editor with zero watermarks: transparent text editing (no white box over logos), smart font matching, in-place QR replacement with color matching, vector/image object detection & OpenCV smart erase.`
- **Topics / Tags:** `pdf-editor`, `free-pdf-editor`, `open-source-pdf`, `no-watermark`, `transparent-pdf`, `pymupdf`, `mupdf`, `fastapi`, `qr-code`, `pdf-font-editor`, `inpainting`, `opencv`, `pdf-xchange-alternative`, `pdf-guru-alternative`, `document-editor`

---

## Keywords People Search For
free PDF editor without watermark, open source PDF editor, edit PDF text without white box, preserve background logo when editing PDF, PDF font missing replacement without glitch, replace QR code in PDF keep color, remove stamp from PDF, edit scanned PDF free, local offline PDF editor Python, PDF-XChange Editor free alternative, PDF Guru free alternative, Adobe Acrobat free alternative.

---

## License
Released under the **MIT License** — completely free to use, modify, and share.
