/**
 * PDF Studio Pro - Interactive Frontend Controller
 * Connects directly to the PyMuPDF content-stream engine for:
 *  - True transparent text editing (fill=None, zero white box over logos)
 *  - Smart font detection, auto-matching & global page replacement
 *  - Automatic QR code detection, old-color sampling, replacement & creation
 */

const state = {
  sid: null,
  docInfo: null,
  currentPage: 0,
  zoom: 1.4,
  pageWidthPt: 595,
  pageHeightPt: 842,
  tool: "select", // "select" | "add-text" | "qr"
  spans: [],
  fontsInventory: [],
  pageObjects: [],
  objectFilter: "all",
  selectedObjectId: null,
  customRegion: null, // [x0, y0, x1, y1] in PDF points
  isDraggingRegion: false,
  dragStartPx: null,
  availableFonts: [],
  selectedSpan: null,
  addTextPoint: null, // {x, y} in PDF points
  detectedQRs: [],
  selectedQR: null, // detected QR object when replacing
  detectedWatermarks: [],
  layers: [],
  selectedLayerId: null,
  multiSelectedLayerIds: new Set(),
  lockedLayerIds: new Set(),
  dragLayerState: null,
};

// DOM Refs
const $ = (id) => document.getElementById(id);

const welcomeCard = $("welcomeCard");
const canvasStage = $("canvasStage");
const pageWrapper = $("pageWrapper");
const pageImage = $("pageImage");
const imageOverlay = $("imageOverlay");
const textOverlay = $("textOverlay");
const qrOverlay = $("qrOverlay");
const watermarkOverlay = $("watermarkOverlay");
const layerHighlightOverlay = $("layerHighlightOverlay");
const drawBox = $("drawBox");
const pagesList = $("pagesList");
const pageCountPill = $("pageCountPill");
const docNameBadge = $("docNameBadge");
const compareBtn = $("compareBtn");
const downloadBtn = $("downloadBtn");
const undoBtn = $("undoBtn");
const redoBtn = $("redoBtn");
const zoomLabel = $("zoomLabel");

// ---------------------------------------------------------------------------
// Toasts & Helpers
// ---------------------------------------------------------------------------

function toast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 3200);
}

function syncColorPair(pickerId, hexId) {
  const picker = $(pickerId);
  const hex = $(hexId);
  picker.addEventListener("input", () => {
    hex.value = picker.value;
    if (pickerId.startsWith("qr")) updateQrPreview();
  });
  hex.addEventListener("input", () => {
    if (/^#[0-9a-fA-F]{6}$/.test(hex.value.trim())) {
      picker.value = hex.value.trim();
      if (pickerId.startsWith("qr")) updateQrPreview();
    }
  });
}

function switchTab(name) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === name);
  });
  document.querySelectorAll(".tab-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${name}`);
  });
}

function setTool(tool) {
  state.tool = tool;
  document.querySelectorAll(".tool-btn[data-tool]").forEach((b) => {
    b.classList.toggle("active", b.dataset.tool === tool);
  });
  pageWrapper.style.cursor = tool === "region" ? "crosshair" : tool === "move" ? "grab" : "default";
  if (tool === "qr") switchTab("qr");
  if (tool === "select") switchTab("edit");
  if (tool === "move") {
    switchTab("layers");
    renderLayerHighlights();
    toast("Click & drag any layer on the page with your mouse to move it!", "info");
  }
  if (tool === "region") {
    switchTab("images");
    toast("Drag a box around ANY object (even inside a picture)!", "info");
  }
  if (tool === "add-text") {
    switchTab("edit");
    toast("Click anywhere on the PDF page to add transparent text.", "info");
  }
}

function updateDocControls(info) {
  state.docInfo = info;
  docNameBadge.textContent = info.filename;
  pageCountPill.textContent = info.page_count;
  compareBtn.disabled = false;
  $("healthBtn").disabled = false;
  downloadBtn.disabled = false;
  undoBtn.disabled = !info.can_undo;
  redoBtn.disabled = !info.can_redo;
  $("pgRotateBtn").disabled = false;
  $("pgDupBtn").disabled = false;
  $("pgBlankBtn").disabled = false;
  $("pgDelBtn").disabled = info.page_count <= 1;
}

// ---------------------------------------------------------------------------
// PDF Upload & Loading
// ---------------------------------------------------------------------------

async function handlePdfUpload(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  toast(`Loading "${file.name}"...`, "info");

  try {
    const res = await fetch("/api/upload", { method: "POST", body: fd });
    if (!res.ok) throw new Error((await res.json()).detail || "Upload failed");
    const info = await res.json();
    state.sid = info.session_id;
    state.currentPage = 0;
    state.selectedSpan = null;
    state.selectedQR = null;
    state.detectedQRs = [];
    updateDocControls(info);

    welcomeCard.classList.add("hidden");
    canvasStage.classList.remove("hidden");

    await loadAvailableFonts();
    buildThumbnails();
    await loadPage(0);
    toast("PDF loaded! Click any text to edit transparently.", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadAvailableFonts() {
  if (!state.sid) return;
  const res = await fetch(`/api/doc/${state.sid}/fonts`);
  const data = await res.json();
  state.availableFonts = data.fonts || [];
  const select = $("editFontSelect");
  select.innerHTML = "";
  for (const f of state.availableFonts) {
    const opt = document.createElement("option");
    opt.value = f.id;
    opt.textContent = f.name;
    select.appendChild(opt);
  }
}

function buildThumbnails() {
  pagesList.innerHTML = "";
  if (!state.docInfo) return;
  for (const p of state.docInfo.pages) {
    const card = document.createElement("div");
    card.className = `page-thumb ${p.index === state.currentPage ? "active" : ""}`;
    card.dataset.page = p.index;

    const imgWrap = document.createElement("div");
    imgWrap.className = "thumb-wrap";
    const img = document.createElement("img");
    img.alt = `Page ${p.index + 1}`;
    img.loading = "lazy";
    img.src = `/api/doc/${state.sid}/page/${p.index}/render?zoom=0.25&t=${Date.now()}`;
    img.onerror = () => {
      imgWrap.innerHTML = `<div class="thumb-fallback">P.${p.index + 1}</div>`;
    };
    imgWrap.appendChild(img);

    const label = document.createElement("span");
    label.textContent = `Page ${p.index + 1}`;
    card.appendChild(imgWrap);
    card.appendChild(label);
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("text/plain", String(p.index));
      card.style.opacity = "0.5";
    });
    card.addEventListener("dragend", () => {
      card.style.opacity = "1";
    });
    card.addEventListener("dragover", (e) => {
      e.preventDefault();
      card.style.borderColor = "#10b981";
    });
    card.addEventListener("dragleave", () => {
      card.style.borderColor = "";
    });
    card.addEventListener("drop", async (e) => {
      e.preventDefault();
      card.style.borderColor = "";
      const fromIdx = parseInt(e.dataTransfer.getData("text/plain"), 10);
      const toIdx = p.index;
      if (Number.isNaN(fromIdx) || fromIdx === toIdx) return;
      const order = state.docInfo.pages.map((pg) => pg.index);
      const [moved] = order.splice(fromIdx, 1);
      order.splice(toIdx, 0, moved);
      await runPageOp("reorder", { order }, `Moved page ${fromIdx + 1} → ${toIdx + 1}!`);
    });
    card.addEventListener("click", () => loadPage(p.index));
    pagesList.appendChild(card);
  }
}

async function loadPage(index) {
  if (!state.sid) return;
  state.currentPage = index;
  state.selectedSpan = null;
  state.selectedQR = null;

  document.querySelectorAll(".page-thumb").forEach((el) => {
    el.classList.toggle("active", Number(el.dataset.page) === index);
  });

  // Render crisp image directly from MuPDF engine
  const imgUrl = `/api/doc/${state.sid}/page/${index}/render?zoom=${state.zoom}&t=${Date.now()}`;
  await new Promise((resolve) => {
    pageImage.onload = resolve;
    pageImage.src = imgUrl;
  });

  // Fetch exact text spans, font inventory & ALL smart objects (raster + vector + sub-objects)
  const [spansRes, objRes] = await Promise.all([
    fetch(`/api/doc/${state.sid}/page/${index}/spans`),
    fetch(`/api/doc/${state.sid}/page/${index}/objects`),
  ]);
  const data = await spansRes.json();
  const objData = await objRes.json();
  state.pageWidthPt = data.width;
  state.pageHeightPt = data.height;
  state.spans = data.spans || [];
  state.fontsInventory = data.fonts || [];
  state.pageObjects = objData.objects || [];
  state.selectedObjectId = null;
  state.customRegion = null;
  drawBox.classList.add("hidden");
  $("regionActionCard").classList.add("hidden");

  if (objData.counts) {
    $("cntAll").textContent = objData.counts.all;
    $("cntImage").textContent = objData.counts.image;
    $("cntVector").textContent = objData.counts.vector;
    $("cntSub").textContent = objData.counts.sub;
  }

  renderImageOverlay();
  renderTextOverlay();
  renderQrOverlay();
  renderWatermarkOverlay();
  renderFontsInventory();
  renderImagesInventory();
  loadLayersPanel();
  zoomLabel.textContent = `${Math.round((state.zoom / 1.4) * 100)}%`;
  const total = state.docInfo ? state.docInfo.page_count : 1;
  $("pageNavLabel").textContent = `${index + 1} / ${total}`;
  $("prevPageBtn").disabled = index <= 0;
  $("nextPageBtn").disabled = index >= total - 1;
}

function clearAllSelections() {
  state.selectedSpan = null;
  state.addTextPoint = null;
  state.selectedObjectId = null;
  state.customRegion = null;
  drawBox.classList.add("hidden");
  $("regionActionCard").classList.add("hidden");
  document.querySelectorAll(".span-box.selected, .img-box.selected, .img-card.active").forEach((el) => {
    el.classList.remove("selected", "active");
  });
  closeEditForm();
  if (state.selectedQR) cancelQrReplace();
}

function getFilteredObjects() {
  if (state.objectFilter === "all") return state.pageObjects;
  return state.pageObjects.filter((o) => o.kind === state.objectFilter);
}

function renderImageOverlay() {
  imageOverlay.innerHTML = "";
  const showOutlines = $("showImageBoxesToggle").checked;
  imageOverlay.classList.toggle("show-img-outlines", showOutlines);

  const scaleX = pageImage.clientWidth / state.pageWidthPt;
  const scaleY = pageImage.clientHeight / state.pageHeightPt;
  const pageArea = state.pageWidthPt * state.pageHeightPt;

  // Sort smallest / foreground objects on TOP so huge background logos NEVER steal clicks!
  const sorted = [...getFilteredObjects()].sort((a, b) => {
    const areaA = (a.bbox[2] - a.bbox[0]) * (a.bbox[3] - a.bbox[1]);
    const areaB = (b.bbox[2] - b.bbox[0]) * (b.bbox[3] - b.bbox[1]);
    return areaB - areaA;
  });

  for (const obj of sorted) {
    const [x0, y0, x1, y1] = obj.bbox;
    const objArea = (x1 - x0) * (y1 - y0);
    const isLargeBg = obj.kind === "image" && objArea / Math.max(pageArea, 1) > 0.45;
    const box = document.createElement("div");
    box.className = `img-box ${obj.kind} ${state.selectedObjectId === obj.id ? "selected" : ""}`;
    box.style.left = `${x0 * scaleX}px`;
    box.style.top = `${y0 * scaleY}px`;
    box.style.width = `${Math.max(10, (x1 - x0) * scaleX)}px`;
    box.style.height = `${Math.max(10, (y1 - y0) * scaleY)}px`;
    // Adobe-style: large background layers don't intercept clicks when foreground items exist!
    if (isLargeBg && !showOutlines) {
      box.style.pointerEvents = "none";
    }
    box.title = isLargeBg
      ? `${obj.label} (Background — select from Objects/Layers tab)`
      : `${obj.label} (${obj.width_pt}×${obj.height_pt}pt)`;
    box.addEventListener("click", (e) => {
      if (state.tool !== "select") return;
      e.stopPropagation();
      state.selectedObjectId = obj.id;
      closeEditForm();
      renderImageOverlay();
      renderImagesInventory();
      switchTab("images");
    });
    imageOverlay.appendChild(box);
  }
}

async function runDeepRemoveStamp(bbox, removeText = true, removeVectors = true) {
  try {
    toast("Removing scattered letters & vector stamp (keeping logos & BG color intact)...", "info");
    const res = await fetch(`/api/doc/${state.sid}/layers/deep-remove-stamp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        page_index: state.currentPage,
        bbox,
        remove_scattered_text: removeText,
        remove_vector_shapes: removeVectors,
      }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Deep remove failed");
    const data = await res.json();
    updateDocControls(data.info);
    buildThumbnails();
    await loadPage(state.currentPage);
    toast(
      `Removed ${data.stats.chars_removed} stamp char(s) + vectors! Preserved ${data.stats.body_spans_preserved} body text span(s) & all logos.`,
      "success"
    );
  } catch (err) {
    toast(err.message, "error");
  }
}

async function runSmartErase(bbox, mode = "inpaint") {
  try {
    toast(mode === "inpaint" ? "Smart-erasing & reconstructing background..." : "Cutting transparently...", "info");
    const res = await fetch(`/api/doc/${state.sid}/smart-erase`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_index: state.currentPage, bbox, mode }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Smart erase failed");
    updateDocControls(await res.json());
    buildThumbnails();
    await loadPage(state.currentPage);
    toast(mode === "inpaint" ? "Erased seamlessly!" : "Removed transparently!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function openRegionInQrStudio(bbox) {
  try {
    const res = await fetch(`/api/doc/${state.sid}/region-colors`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ page_index: state.currentPage, bbox }),
    });
    const colors = res.ok ? await res.json() : { fg_color: "#000000", bg_color: "#ffffff" };
    state.selectedQR = { id: 99, data: "", bbox, fg_color: colors.fg_color, bg_color: colors.bg_color };
    $("qrModeBadge").textContent = "Replacing Selected Region w/ QR";
    $("qrFgColor").value = colors.fg_color;
    $("qrFgHex").value = colors.fg_color;
    $("qrBgColor").value = colors.bg_color;
    $("qrBgHex").value = colors.bg_color;
    $("qrTransparentBg").checked = false;
    $("applyQrBtn").textContent = "Replace Region w/ QR";
    $("cancelQrReplaceBtn").classList.remove("hidden");
    switchTab("qr");
    updateQrPreview();
    toast(`Sampled colors (${colors.fg_color} on ${colors.bg_color})! Enter QR link & click Replace.`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderImagesInventory() {
  const container = $("imagesInventory");
  const list = getFilteredObjects();
  $("imagesCountBadge").textContent = state.pageObjects.length;
  container.innerHTML = "";

  if (!list.length) {
    container.innerHTML = '<div class="empty-hint">No objects found in this category.</div>';
    return;
  }

  for (const obj of list) {
    const card = document.createElement("div");
    card.className = `img-card ${state.selectedObjectId === obj.id ? "active" : ""}`;

    const top = document.createElement("div");
    top.className = "img-card-top";
    const subMeta =
      obj.kind === "image"
        ? `${obj.width_px}×${obj.height_px}px · xref ${obj.xref}`
        : obj.kind === "vector"
        ? `${obj.path_count} vector paths`
        : "Detected inside picture";
    top.innerHTML = `
      <div class="img-thumb-wrap">${obj.thumbnail ? `<img src="${obj.thumbnail}" alt="obj" />` : "OBJ"}</div>
      <div class="img-card-meta">
        <span class="obj-kind-pill ${obj.kind}">${obj.kind === "sub" ? "Inside Pic" : obj.kind}</span>
        <strong>${obj.label}</strong>
        <div>${subMeta}</div>
        <div>Box: ${obj.width_pt} × ${obj.height_pt} pt</div>
      </div>
    `;
    top.style.cursor = "pointer";
    top.addEventListener("click", () => {
      state.selectedObjectId = obj.id;
      $("showImageBoxesToggle").checked = true;
      renderImageOverlay();
      renderImagesInventory();
    });

    const actions = document.createElement("div");
    actions.className = "img-card-actions-4";

    if (obj.kind === "image" && obj.xref > 0) {
      const replaceLabel = document.createElement("label");
      replaceLabel.className = "btn btn-primary btn-sm file-btn";
      replaceLabel.textContent = "Replace";
      const fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.accept = "image/png,image/jpeg,image/webp";
      fileInput.hidden = true;
      fileInput.addEventListener("change", async (e) => {
        const f = e.target.files[0];
        if (!f) return;
        const fd = new FormData();
        fd.append("file", f);
        try {
          const res = await fetch(
            `/api/doc/${state.sid}/replace-image?page_index=${state.currentPage}&xref=${obj.xref}`,
            { method: "POST", body: fd }
          );
          if (!res.ok) throw new Error((await res.json()).detail || "Replace failed");
          updateDocControls(await res.json());
          buildThumbnails();
          await loadPage(state.currentPage);
          toast("Image replaced cleanly inside exact original frame!", "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });
      replaceLabel.appendChild(fileInput);

      const noBgBtn = document.createElement("button");
      noBgBtn.className = "btn btn-ghost btn-sm";
      noBgBtn.textContent = "No White BG";
      noBgBtn.addEventListener("click", async () => {
        try {
          const res = await fetch(`/api/doc/${state.sid}/remove-white-bg`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ page_index: state.currentPage, xref: obj.xref, tolerance: 34 }),
          });
          if (!res.ok) throw new Error((await res.json()).detail || "Remove BG failed");
          updateDocControls(await res.json());
          await loadPage(state.currentPage);
          toast("White background removed (transparent in-place)!", "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });

      const exportBtn = document.createElement("a");
      exportBtn.className = "btn btn-ghost btn-sm";
      exportBtn.textContent = "Save";
      exportBtn.href = `/api/doc/${state.sid}/image/${obj.xref}/download`;

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        try {
          const res = await fetch(`/api/doc/${state.sid}/delete-image`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ page_index: state.currentPage, xref: obj.xref, bbox: obj.bbox }),
          });
          if (!res.ok) throw new Error((await res.json()).detail || "Delete failed");
          updateDocControls(await res.json());
          buildThumbnails();
          await loadPage(state.currentPage);
          toast("Image removed cleanly!", "success");
        } catch (err) {
          toast(err.message, "error");
        }
      });

      actions.appendChild(replaceLabel);
      actions.appendChild(noBgBtn);
      actions.appendChild(exportBtn);
      actions.appendChild(delBtn);
    } else {
      const deepBtn = document.createElement("button");
      deepBtn.className = "btn btn-primary btn-sm";
      deepBtn.textContent = "🛡 Deep Remove";
      deepBtn.title = "Removes vector ring & ALL scattered letters — keeps background color & underlying logos 100% intact!";
      deepBtn.addEventListener("click", () => runDeepRemoveStamp(obj.bbox, true, true));

      const qrBtn = document.createElement("button");
      qrBtn.className = "btn btn-accent btn-sm";
      qrBtn.textContent = "Replace w/ QR";
      qrBtn.addEventListener("click", () => openRegionInQrStudio(obj.bbox));

      const cropBtn = document.createElement("a");
      cropBtn.className = "btn btn-ghost btn-sm";
      cropBtn.textContent = "Save PNG";
      const [x0, y0, x1, y1] = obj.bbox;
      cropBtn.href = `/api/doc/${state.sid}/page/${state.currentPage}/region-export?x0=${x0}&y0=${y0}&x1=${x1}&y1=${y1}`;

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = "Delete";
      delBtn.title = "Remove this stamp/graphic cleanly (keeps background color & images)";
      delBtn.addEventListener("click", () => runDeepRemoveStamp(obj.bbox, true, true));

      actions.appendChild(deepBtn);
      actions.appendChild(qrBtn);
      actions.appendChild(cropBtn);
      actions.appendChild(delBtn);
    }

    card.appendChild(top);
    card.appendChild(actions);
    container.appendChild(card);
  }
}

function renderTextOverlay() {
  textOverlay.innerHTML = "";
  const showOutlines = $("showBoxesToggle").checked;
  textOverlay.classList.toggle("show-outlines", showOutlines);

  const scaleX = pageImage.clientWidth / state.pageWidthPt;
  const scaleY = pageImage.clientHeight / state.pageHeightPt;

  for (const sp of state.spans) {
    const [x0, y0, x1, y1] = sp.bbox;
    const box = document.createElement("div");
    box.className = "span-box";
    box.style.left = `${x0 * scaleX}px`;
    box.style.top = `${y0 * scaleY}px`;
    box.style.width = `${Math.max(8, (x1 - x0) * scaleX)}px`;
    box.style.height = `${Math.max(8, (y1 - y0) * scaleY)}px`;
    box.title = `${sp.text}\nFont: ${sp.clean_font} (${sp.size}pt)`;

    box.addEventListener("click", (e) => {
      if (state.tool !== "select") return;
      e.stopPropagation();
      selectSpanForEdit(sp, box);
    });
    textOverlay.appendChild(box);
  }
}

function selectSpanForEdit(sp, boxEl) {
  state.selectedSpan = sp;
  state.addTextPoint = null;
  document.querySelectorAll(".span-box.selected").forEach((el) => el.classList.remove("selected"));
  if (boxEl) boxEl.classList.add("selected");

  switchTab("edit");
  $("editEmptyState").classList.add("hidden");
  $("textEditForm").classList.remove("hidden");
  $("origFontInfoBox").classList.remove("hidden");
  $("removeModeField").classList.remove("hidden");
  $("deleteTextBtn").classList.remove("hidden");

  $("editModeBadge").textContent = "Editing Existing Text (Zero White-Box)";
  $("applyTextEditBtn").textContent = "Apply Transparent Edit";

  $("origFontName").textContent = sp.clean_font;
  const embTag = $("origFontEmbedded");
  embTag.textContent = sp.is_embedded ? "Embedded" : "Not Embedded";
  embTag.className = sp.is_embedded ? "tag" : "tag warn";

  const subTag = $("origFontSubset");
  subTag.textContent = sp.is_subset ? "Subsetted" : "Full Font";
  subTag.className = sp.is_subset ? "tag warn" : "tag";

  $("origFontSuggestion").textContent = `Smart Match: ${sp.suggested_font_name}`;

  $("editTextContent").value = sp.text;
  $("editFontSize").value = sp.size;
  $("editTextColor").value = sp.color;
  $("editTextColorHex").value = sp.color;
  $("editFontSelect").value = sp.suggested_font_id || "base14:helv";

  // Reset Background Color to Transparent (none) by default
  $("useBgColorToggle").checked = false;
  $("solidBgWrap").classList.add("hidden");
  $("bgTransparentPill").classList.remove("hidden");
}

function openAddTextForm(pdfX, pdfY) {
  state.selectedSpan = null;
  state.addTextPoint = { x: pdfX, y: pdfY };
  document.querySelectorAll(".span-box.selected").forEach((el) => el.classList.remove("selected"));

  switchTab("edit");
  $("editEmptyState").classList.add("hidden");
  $("textEditForm").classList.remove("hidden");
  $("origFontInfoBox").classList.add("hidden");
  $("removeModeField").classList.add("hidden");
  $("deleteTextBtn").classList.add("hidden");

  $("editModeBadge").textContent = `Add New Text at (${Math.round(pdfX)}, ${Math.round(pdfY)})`;
  $("applyTextEditBtn").textContent = "Insert Transparent Text";
  $("editTextContent").value = "";
  $("editTextContent").focus();
}

function closeEditForm() {
  state.selectedSpan = null;
  state.addTextPoint = null;
  document.querySelectorAll(".span-box.selected").forEach((el) => el.classList.remove("selected"));
  $("textEditForm").classList.add("hidden");
  $("editEmptyState").classList.remove("hidden");
}

async function applyTextEdit(deleteMode = false) {
  if (!state.sid) return;

  const fontId = $("editFontSelect").value;
  const fontSize = parseFloat($("editFontSize").value) || 12;
  const colorHex = $("editTextColorHex").value.trim() || "#000000";

  try {
    if (state.selectedSpan) {
      const useBg = $("useBgColorToggle").checked;
      const payload = {
        page_index: state.currentPage,
        bbox: state.selectedSpan.bbox,
        origin: state.selectedSpan.origin,
        new_text: deleteMode ? "" : $("editTextContent").value,
        font_id: fontId,
        font_size: fontSize,
        color_hex: colorHex,
        remove_mode: useBg ? "solid" : "transparent",
        bg_fill_hex: $("solidBgHex").value.trim() || "#ffffff",
      };
      const res = await fetch(`/api/doc/${state.sid}/edit-text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Edit failed");
      updateDocControls(await res.json());
      toast(
        deleteMode ? "Text removed transparently (background intact)!" : "Text updated transparently!",
        "success"
      );
    } else if (state.addTextPoint) {
      const txt = $("editTextContent").value;
      if (!txt.trim()) {
        toast("Please enter some text to add.", "error");
        return;
      }
      const res = await fetch(`/api/doc/${state.sid}/add-text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          page_index: state.currentPage,
          x: state.addTextPoint.x,
          y: state.addTextPoint.y,
          text: txt,
          font_id: fontId,
          font_size: fontSize,
          color_hex: colorHex,
        }),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Insert failed");
      updateDocControls(await res.json());
      toast("Transparent text added!", "success");
    }

    closeEditForm();
    buildThumbnails();
    await loadPage(state.currentPage);
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Fonts Inventory & Global Page Font Replacement
// ---------------------------------------------------------------------------

function renderFontsInventory() {
  const container = $("fontsInventory");
  $("fontsCountBadge").textContent = state.fontsInventory.length;
  container.innerHTML = "";

  if (!state.fontsInventory.length) {
    container.innerHTML = '<div class="empty-hint">No editable text fonts detected on this page.</div>';
    return;
  }

  for (const f of state.fontsInventory) {
    const card = document.createElement("div");
    card.className = "font-card";

    const select = document.createElement("select");
    for (const af of state.availableFonts) {
      const opt = document.createElement("option");
      opt.value = af.id;
      opt.textContent = af.name;
      if (af.id === f.suggested_font_id) opt.selected = true;
      select.appendChild(opt);
    }

    const replaceBtn = document.createElement("button");
    replaceBtn.className = "btn btn-primary";
    replaceBtn.textContent = "Replace All";
    replaceBtn.addEventListener("click", async () => {
      try {
        toast(`Replacing "${f.clean_name}" transparently...`, "info");
        const res = await fetch(`/api/doc/${state.sid}/replace-font`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            page_index: state.currentPage,
            target_clean_font: f.clean_name,
            replacement_font_id: select.value,
          }),
        });
        if (!res.ok) throw new Error((await res.json()).detail || "Replace failed");
        const data = await res.json();
        updateDocControls(data.info);
        await loadPage(state.currentPage);
        toast(`Replaced ${data.replaced} text spans cleanly!`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    card.innerHTML = `
      <div class="font-card-head">
        <div class="font-card-name">${f.clean_name}</div>
        <span class="pill">${f.count}×</span>
      </div>
      <div class="fm-tags">
        <span class="tag ${f.is_embedded ? "" : "warn"}">${f.is_embedded ? "Embedded" : "Missing"}</span>
        <span class="tag ${f.is_subset ? "warn" : ""}">${f.is_subset ? "Subset" : "Full"}</span>
      </div>
      <div class="font-card-sample">"${f.sample.replace(/</g, "&lt;")}"</div>
    `;

    const actions = document.createElement("div");
    actions.className = "font-card-actions";
    actions.appendChild(select);
    actions.appendChild(replaceBtn);
    card.appendChild(actions);
    container.appendChild(card);
  }
}

async function handleCustomFontUpload(file) {
  if (!file || !state.sid) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await fetch(`/api/doc/${state.sid}/fonts/upload`, {
      method: "POST",
      body: fd,
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Font upload failed");
    const fontInfo = await res.json();
    await loadAvailableFonts();
    $("editFontSelect").value = fontInfo.id;
    renderFontsInventory();
    toast(`Uploaded font: ${fontInfo.name}`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// QR Code Studio (Auto-Detect, Old Color Extraction & Replace)
// ---------------------------------------------------------------------------

async function updateQrPreview() {
  const data = $("qrDataInput").value.trim() || "https://example.com";
  const border = Math.max(0, parseInt($("qrBorder").value || "0", 10));
  try {
    const res = await fetch("/api/qr/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        data,
        fg_color: $("qrFgHex").value.trim() || "#000000",
        bg_color: $("qrBgHex").value.trim() || "#ffffff",
        transparent_bg: $("qrTransparentBg").checked,
        ec_level: $("qrEcLevel").value,
        border,
      }),
    });
    if (res.ok) {
      const json = await res.json();
      $("qrPreviewImg").src = json.data_url;
    }
  } catch (_) {}
}

async function detectQRsOnPage() {
  if (!state.sid) return;
  toast("Scanning page for QR codes & sampling colors...", "info");
  try {
    const res = await fetch(`/api/doc/${state.sid}/page/${state.currentPage}/qr-detect`);
    const data = await res.json();
    state.detectedQRs = data.qr_codes || [];
    renderQrOverlay();
    renderDetectedQrList();
    if (state.detectedQRs.length) {
      toast(`Found ${state.detectedQRs.length} QR code(s) with old colors extracted!`, "success");
    } else {
      toast("No existing QR codes detected on this page. You can still place a new one!", "info");
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderQrOverlay() {
  qrOverlay.innerHTML = "";
  const scaleX = pageImage.clientWidth / state.pageWidthPt;
  const scaleY = pageImage.clientHeight / state.pageHeightPt;

  for (const qr of state.detectedQRs) {
    const [x0, y0, x1, y1] = qr.bbox;
    const box = document.createElement("div");
    box.className = `qr-box ${state.selectedQR && state.selectedQR.id === qr.id ? "selected" : ""}`;
    box.style.left = `${x0 * scaleX}px`;
    box.style.top = `${y0 * scaleY}px`;
    box.style.width = `${(x1 - x0) * scaleX}px`;
    box.style.height = `${(y1 - y0) * scaleY}px`;
    box.innerHTML = `<span class="qr-box-label">QR #${qr.id + 1}</span>`;
    box.addEventListener("click", (e) => {
      e.stopPropagation();
      selectDetectedQR(qr);
    });
    qrOverlay.appendChild(box);
  }
}

function renderDetectedQrList() {
  const list = $("detectedQrList");
  list.innerHTML = "";
  for (const qr of state.detectedQRs) {
    const card = document.createElement("div");
    card.className = `detected-qr-card ${state.selectedQR && state.selectedQR.id === qr.id ? "active" : ""}`;
    card.innerHTML = `
      <div class="dqr-data">QR #${qr.id + 1}: ${qr.data}</div>
      <div class="dqr-colors">
        <span><span class="swatch" style="background:${qr.fg_color}"></span>Old Color: ${qr.fg_color}</span>
        <span><span class="swatch" style="background:${qr.bg_color}"></span>BG: ${qr.bg_color}</span>
      </div>
    `;
    card.addEventListener("click", () => selectDetectedQR(qr));
    list.appendChild(card);
  }
}

function selectDetectedQR(qr) {
  state.selectedQR = qr;
  switchTab("qr");
  $("qrModeBadge").textContent = `Replacing QR #${qr.id + 1} (Old Color Loaded!)`;
  $("qrDataInput").value = qr.data.startsWith("(Unreadable") ? "" : qr.data;
  $("qrFgColor").value = qr.fg_color;
  $("qrFgHex").value = qr.fg_color;
  $("qrBgColor").value = qr.bg_color;
  $("qrBgHex").value = qr.bg_color;
  $("qrTransparentBg").checked = false;
  $("applyQrBtn").textContent = `Replace QR #${qr.id + 1} in Place`;
  $("cancelQrReplaceBtn").classList.remove("hidden");
  renderQrOverlay();
  renderDetectedQrList();
  updateQrPreview();
}

function cancelQrReplace() {
  state.selectedQR = null;
  $("qrModeBadge").textContent = "New QR Code";
  $("applyQrBtn").textContent = "Place QR on Page";
  $("cancelQrReplaceBtn").classList.add("hidden");
  renderQrOverlay();
  renderDetectedQrList();
}

async function applyQR(customBbox = null) {
  if (!state.sid) return;
  const data = $("qrDataInput").value.trim();
  if (!data) {
    toast("Please enter QR content (URL or text).", "error");
    return;
  }

  let bbox = customBbox;
  let replaceExisting = false;

  if (state.selectedQR && !customBbox) {
    bbox = state.selectedQR.bbox;
    replaceExisting = true;
  } else if (!bbox) {
    const size = parseFloat($("qrSizePt").value) || 90;
    bbox = [
      (state.pageWidthPt - size) / 2,
      (state.pageHeightPt - size) / 2,
      (state.pageWidthPt + size) / 2,
      (state.pageHeightPt + size) / 2,
    ];
  }

  try {
    const res = await fetch(`/api/doc/${state.sid}/qr-apply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        page_index: state.currentPage,
        data,
        bbox,
        fg_color: $("qrFgHex").value.trim() || "#000000",
        bg_color: $("qrBgHex").value.trim() || "#ffffff",
        transparent_bg: $("qrTransparentBg").checked,
        replace_existing: replaceExisting,
        ec_level: $("qrEcLevel").value,
        border: Math.max(0, parseInt($("qrBorder").value || "0", 10)),
      }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "QR apply failed");
    updateDocControls(await res.json());
    toast(replaceExisting ? "QR code replaced using matched color!" : "QR code placed on page!", "success");
    cancelQrReplace();
    state.detectedQRs = [];
    buildThumbnails();
    await loadPage(state.currentPage);
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Intelligent Watermark Inspector (4-Category Forensic Classification)
// ---------------------------------------------------------------------------

function renderWatermarkOverlay() {
  if (watermarkOverlay) watermarkOverlay.innerHTML = "";
}

async function detectWatermarksAllPages() {
  if (!state.sid) return toast("Open a PDF first.", "error");
  toast("Running forensic watermark & timeline scan...", "info");
  try {
    const res = await fetch(`/api/doc/${state.sid}/watermarks/detect`);
    if (!res.ok) throw new Error((await res.json()).detail || "Inspection failed");
    const data = await res.json();
    state.detectedWatermarks = data.watermarks || [];
    renderWatermarkOverlay();

    // Render Forensic Timeline summary
    const tl = data.timeline || {};
    const tlCard = $("wmTimelineCard");
    tlCard.classList.remove("hidden");
    tlCard.innerHTML = `
      <div><strong>Created:</strong> ${tl.created} · <strong>Modified:</strong> ${tl.modified}</div>
      <div><strong>Revisions (<code>%%EOF</code>):</strong> ${tl.revision_count} ${tl.has_incremental_updates ? '<span class="wm-later-badge">Modified Later</span>' : ""}</div>
      <div><strong>Producer:</strong> ${tl.producer}</div>
      <div><strong>Signatures:</strong> ${tl.signature_count} · <strong>Body Font:</strong> ${tl.body_font}</div>
    `;

    // Show one-click "Remove Verified Editor Branding" only if Category A items exist
    const has3p = (data.counts?.third_party_branding || 0) > 0;
    $("wmRemoveVerifiedBtn").classList.toggle("hidden", !has3p);
    if (has3p) {
      $("wmRemoveVerifiedBtn").textContent = `Remove Verified Editor Branding (${data.counts.third_party_branding})`;
    }

    const list = $("watermarksList");
    list.innerHTML = "";
    if (!state.detectedWatermarks.length) {
      list.innerHTML = '<div class="empty-hint">Clean PDF! No watermarks, trial stamps, or suspicious overlays detected. Normal body text was safely ignored.</div>';
      return toast("Clean PDF — zero watermarks detected!", "success");
    }

    for (const wm of state.detectedWatermarks) {
      const card = document.createElement("div");
      card.className = "wm-card";
      card.style.borderLeftColor = wm.color;
      const safeVal = (wm.value || "").replace(/</g, "&lt;");
      const laterBadge = wm.added_later ? '<span class="wm-later-badge">Added Later</span>' : "";
      card.innerHTML = `
        <div class="img-card-top">
          <div class="img-thumb-wrap">${wm.thumbnail ? `<img src="${wm.thumbnail}" alt="wm" />` : "WM"}</div>
          <div class="img-card-meta">
            <strong style="color:${wm.color}">${wm.category_label} · ${Math.round(wm.confidence * 100)}%${laterBadge}</strong>
            <div>Page ${wm.page_index + 1} · ${wm.kind} · rot ${wm.rotation}° · op ${Math.round(wm.opacity * 100)}%</div>
            <div>"${safeVal.slice(0, 48)}"</div>
          </div>
        </div>
        <div class="wm-why">${wm.explanation}</div>
      `;

      if (wm.protected) {
        const lock = document.createElement("div");
        lock.className = "wm-locked-badge";
        lock.textContent = "Protected Security Marking — Auto-Removal Blocked";
        card.appendChild(lock);
      } else {
        const actions = document.createElement("div");
        actions.className = "img-card-actions-4";
        const jumpBtn = document.createElement("button");
        jumpBtn.className = "btn btn-ghost btn-sm";
        jumpBtn.textContent = `Go to P.${wm.page_index + 1}`;
        jumpBtn.addEventListener("click", () => loadPage(wm.page_index));

        const rmBtn = document.createElement("button");
        rmBtn.className = "btn btn-danger btn-sm";
        rmBtn.textContent = "Remove";
        rmBtn.addEventListener("click", () => removeWatermarkItem(wm, "page"));

        actions.appendChild(jumpBtn);
        actions.appendChild(rmBtn);
        card.appendChild(actions);
      }
      list.appendChild(card);
    }
    toast(`Inspected ${data.total_pages} page(s): ${state.detectedWatermarks.length} item(s) classified.`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function removeVerifiedBranding() {
  if (!$("wmPermissionCheck").checked) {
    return toast("Please check the permission box first.", "error");
  }
  try {
    const res = await fetch(`/api/doc/${state.sid}/watermarks/remove-verified-branding`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ user_confirmed_permission: true }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Removal failed");
    const data = await res.json();
    updateDocControls(data.info);
    buildThumbnails();
    await loadPage(state.currentPage);
    await detectWatermarksAllPages();
    toast(`Removed ${data.removed} verified editor branding item(s)! Protected & user items untouched.`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function removeWatermarkItem(wm, scope = "all") {
  if (!state.sid) return;
  if (!$("wmPermissionCheck").checked) {
    return toast("Please check the permission box first.", "error");
  }
  try {
    const res = await fetch(`/api/doc/${state.sid}/watermarks/remove`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind: wm.kind,
        value: wm.value || "",
        category: wm.category || "unknown",
        scope,
        page_index: scope === "page" ? (wm.page_index ?? state.currentPage) : state.currentPage,
        xref: wm.xref || null,
        bbox: wm.bbox || null,
        annot_type: wm.annot_type || null,
        user_confirmed_permission: true,
      }),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Removal failed");
    const data = await res.json();
    updateDocControls(data.info);
    if (data.removed > 0) {
      buildThumbnails();
      await loadPage(state.currentPage);
      toast(`Removed ${data.removed} watermark occurrence(s) transparently!`, "success");
    } else {
      toast("No matching occurrences found.", "info");
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Layers (Z-Order, Overlap Awareness & Safe Move)
// ---------------------------------------------------------------------------

function updateMultiMoveBar() {
  const n = state.multiSelectedLayerIds.size;
  const bar = $("multiMoveBar");
  bar.classList.toggle("hidden", n === 0);
  $("multiMoveLabel").textContent = `${n} layer${n === 1 ? "" : "s"} selected`;
}

function renderLayerHighlights() {
  layerHighlightOverlay.innerHTML = "";
  const scaleX = pageImage.clientWidth / state.pageWidthPt;
  const scaleY = pageImage.clientHeight / state.pageHeightPt;

  const activeSet = new Set(state.multiSelectedLayerIds);
  if (state.selectedLayerId) activeSet.add(state.selectedLayerId);

  // Adobe-style: unlocked foreground layers are draggable; locked base/background layers ignore clicks!
  const toDraw =
    state.tool === "move"
      ? state.layers.filter((l) => !state.lockedLayerIds.has(l.id))
      : state.layers.filter((l) => activeSet.has(l.id));

  for (const l of toDraw) {
    const [x0, y0, x1, y1] = l.bbox;
    const isSelected = activeSet.has(l.id);
    const box = document.createElement("div");
    box.className = "layer-highlight-box";
    box.style.left = `${x0 * scaleX}px`;
    box.style.top = `${y0 * scaleY}px`;
    box.style.width = `${Math.max(12, (x1 - x0) * scaleX)}px`;
    box.style.height = `${Math.max(12, (y1 - y0) * scaleY)}px`;
    box.style.zIndex = String(10 + (l.z_index || 0));
    box.style.opacity = isSelected ? "1" : "0.45";
    box.style.borderColor = isSelected ? "#38bdf8" : "#94a3b8";
    box.title = `Drag to move: ${l.label}`;

    // Mouse drag-to-move directly on the PDF page!
    box.addEventListener("mousedown", (e) => {
      e.preventDefault();
      e.stopPropagation();
      state.selectedLayerId = l.id;
      const startX = e.clientX;
      const startY = e.clientY;
      const origLeft = parseFloat(box.style.left);
      const origTop = parseFloat(box.style.top);
      let dxPx = 0;
      let dyPx = 0;

      const onMove = (ev) => {
        dxPx = ev.clientX - startX;
        dyPx = ev.clientY - startY;
        box.style.left = `${origLeft + dxPx}px`;
        box.style.top = `${origTop + dyPx}px`;
      };
      const onUp = async () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        if (Math.abs(dxPx) >= 3 || Math.abs(dyPx) >= 3) {
          const dxPt = +(dxPx / scaleX).toFixed(2);
          const dyPt = +(dyPx / scaleY).toFixed(2);
          if (state.multiSelectedLayerIds.size > 1 && state.multiSelectedLayerIds.has(l.id)) {
            await moveSelectedLayersRaw(dxPt, dyPt);
          } else {
            await moveLayerBy(l, dxPt, dyPt);
          }
        }
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });

    layerHighlightOverlay.appendChild(box);
  }
}

async function moveSelectedLayers(dirX, dirY) {
  const step = parseFloat($("moveStepPt").value) || 12;
  await moveSelectedLayersRaw(dirX * step, dirY * step);
}

async function moveSelectedLayersRaw(dx, dy) {
  const chosen = state.layers.filter((l) => state.multiSelectedLayerIds.has(l.id));
  if (!chosen.length) return;
  try {
    for (const l of chosen) {
      const endpoint = l.kind === "image" ? "move-image" : "move-text";
      const body =
        l.kind === "image"
          ? { page_index: state.currentPage, xref: l.xref, old_bbox: l.bbox, dx, dy }
          : {
              page_index: state.currentPage,
              old_bbox: l.bbox,
              origin: l.origin,
              text: l.text,
              font: l.font,
              font_size: l.size,
              color_hex: l.color,
              dx,
              dy,
            };
      const res = await fetch(`/api/doc/${state.sid}/layers/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Move failed");
      updateDocControls(await res.json());
    }
    buildThumbnails();
    await loadPage(state.currentPage);
    toast(`Moved ${chosen.length} layer(s) together!`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function runAdobeSpecClean() {
  if (!state.sid) return toast("Open a PDF first.", "error");
  try {
    toast("Running lossless PDF-spec watermark cleanup (/Artifact, Form XObject, OCG)...", "info");
    const res = await fetch(`/api/doc/${state.sid}/watermarks/remove-adobe-spec`, { method: "POST" });
    if (!res.ok) throw new Error((await res.json()).detail || "Cleanup failed");
    const data = await res.json();
    updateDocControls(data.info);
    if (data.stats.total_removed > 0) {
      buildThumbnails();
      await loadPage(state.currentPage);
      toast(
        `Cleaned ${data.stats.artifacts_removed} Artifact(s), ${data.stats.xobjects_removed} Form XObject(s), ${data.stats.ocgs_disabled} OCG layer(s) — zero quality loss!`,
        "success"
      );
    } else {
      toast("No Adobe-style /Artifact, Form XObject, or OCG watermark tags found on this PDF.", "info");
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

async function loadLayersPanel() {
  if (!state.sid) return;
  try {
    const res = await fetch(`/api/doc/${state.sid}/page/${state.currentPage}/layers`);
    if (!res.ok) return;
    const data = await res.json();
    const list = $("layersList");
    list.innerHTML = "";
    const layers = data.layers || [];
    state.layers = layers;
    state.multiSelectedLayerIds.clear();
    // Adobe-style auto-lock: base/background layers are locked by default so clicks hit foreground items first!
    state.lockedLayerIds = new Set(layers.filter((l) => l.protects_base).map((l) => l.id));
    updateMultiMoveBar();
    renderLayerHighlights();

    if (!layers.length) {
      list.innerHTML = '<div class="empty-hint">No layers detected on this page.</div>';
      return;
    }

    for (const l of layers) {
      const card = document.createElement("div");
      card.className = `wm-card ${state.selectedLayerId === l.id ? "layer-card-active" : ""}`;
      card.style.borderLeftColor = l.overlaps_below ? "#f59e0b" : l.kind === "image" ? "#3b82f6" : "#10b981";
      const badge = l.overlaps_below
        ? '<span class="wm-later-badge" style="background:rgba(245,158,11,0.22);color:#fcd34d;">Above Logo</span>'
        : l.protects_base
        ? '<span class="wm-later-badge">Base Layer</span>'
        : "";
      const safeLabel = (l.label || "").replace(/</g, "&lt;");

      const checkRow = document.createElement("div");
      checkRow.className = "layer-check-row";
      const chkLabel = document.createElement("label");
      chkLabel.style.cssText = "display:inline-flex;align-items:center;gap:5px;cursor:pointer;";
      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.checked = state.multiSelectedLayerIds.has(l.id);
      chk.addEventListener("change", (e) => {
        e.stopPropagation();
        if (chk.checked) state.multiSelectedLayerIds.add(l.id);
        else state.multiSelectedLayerIds.delete(l.id);
        updateMultiMoveBar();
        renderLayerHighlights();
      });
      chkLabel.appendChild(chk);
      chkLabel.appendChild(document.createTextNode(`Select Z${l.z_index}`));
      checkRow.appendChild(chkLabel);

      const lockBtn = document.createElement("button");
      const isLocked = state.lockedLayerIds.has(l.id);
      lockBtn.className = "btn btn-ghost btn-sm";
      lockBtn.style.cssText = "padding:1px 6px; font-size:10px;";
      lockBtn.textContent = isLocked ? "🔒 Locked" : "🔓 Unlocked";
      lockBtn.title = "Lock/Unlock layer (locked layers ignore mouse clicks on the page)";
      lockBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (state.lockedLayerIds.has(l.id)) state.lockedLayerIds.delete(l.id);
        else state.lockedLayerIds.add(l.id);
        renderLayerHighlights();
        const nowLocked = state.lockedLayerIds.has(l.id);
        lockBtn.textContent = nowLocked ? "🔒 Locked" : "🔓 Unlocked";
      });
      checkRow.appendChild(lockBtn);
      card.appendChild(checkRow);

      const top = document.createElement("div");
      top.className = "img-card-top";
      top.style.cursor = "pointer";
      top.innerHTML = `
        <div class="img-thumb-wrap">${l.thumbnail ? `<img src="${l.thumbnail}" alt="layer" />` : l.kind.toUpperCase()}</div>
        <div class="img-card-meta">
          <strong>${l.role}${badge}</strong>
          <div>"${safeLabel}"</div>
          <div>${l.kind === "image" ? (l.has_alpha ? "Has Alpha Transparency" : "Image") : `${l.size}pt`}</div>
        </div>
      `;
      top.addEventListener("click", () => {
        state.selectedLayerId = l.id;
        document.querySelectorAll("#layersList .wm-card").forEach((c) => c.classList.remove("layer-card-active"));
        card.classList.add("layer-card-active");
        renderLayerHighlights();
        const hl = layerHighlightOverlay.querySelector(".layer-highlight-box");
        if (hl) hl.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
      });
      card.appendChild(top);

      const controls = document.createElement("div");
      controls.style.cssText = "display:grid; grid-template-columns:repeat(4,1fr) auto; gap:4px;";
      const step = () => parseFloat($("moveStepPt").value) || 12;

      const makeMoveBtn = (label, dxFn, dyFn, title) => {
        const b = document.createElement("button");
        b.className = "btn btn-ghost btn-sm";
        b.textContent = label;
        b.title = title;
        b.addEventListener("click", () => moveLayerBy(l, dxFn(step()), dyFn(step())));
        return b;
      };

      const delBtn = document.createElement("button");
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = "✕";
      delBtn.title = "Safely remove ONLY this layer (keeps background & logo intact)";
      delBtn.addEventListener("click", () => deleteSingleLayerSafely(l));

      controls.appendChild(makeMoveBtn("←", (s) => -s, () => 0, "Move left"));
      controls.appendChild(makeMoveBtn("→", (s) => s, () => 0, "Move right"));
      controls.appendChild(makeMoveBtn("↑", () => 0, (s) => -s, "Move up"));
      controls.appendChild(makeMoveBtn("↓", () => 0, (s) => s, "Move down"));
      controls.appendChild(delBtn);

      card.appendChild(controls);
      list.appendChild(card);
    }
  } catch (_) {}
}

async function moveLayerBy(layer, dx, dy) {
  if (!state.sid) return;
  try {
    const endpoint = layer.kind === "image" ? "move-image" : "move-text";
    const body =
      layer.kind === "image"
        ? { page_index: state.currentPage, xref: layer.xref, old_bbox: layer.bbox, dx, dy }
        : {
            page_index: state.currentPage,
            old_bbox: layer.bbox,
            origin: layer.origin,
            text: layer.text,
            font: layer.font,
            font_size: layer.size,
            color_hex: layer.color,
            dx,
            dy,
          };
    const res = await fetch(`/api/doc/${state.sid}/layers/${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error((await res.json()).detail || "Move failed");
    updateDocControls(await res.json());
    buildThumbnails();
    await loadPage(state.currentPage);
    toast("Layer moved transparently!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function deleteSingleLayerSafely(layer) {
  if (!state.sid) return;
  try {
    if (layer.kind === "image") {
      const res = await fetch(`/api/doc/${state.sid}/delete-image`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page_index: state.currentPage, xref: layer.xref, bbox: layer.bbox }),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Delete failed");
      updateDocControls(await res.json());
    } else {
      const res = await fetch(`/api/doc/${state.sid}/edit-text`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          page_index: state.currentPage,
          bbox: layer.bbox,
          origin: layer.origin,
          new_text: "",
          font_id: "base14:helv",
          font_size: layer.size,
          color_hex: layer.color,
          remove_mode: "transparent",
        }),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Delete failed");
      updateDocControls(await res.json());
    }
    buildThumbnails();
    await loadPage(state.currentPage);
    toast("Layer removed safely — background & logos untouched!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Before/After Compare & Transparency Preservation Validation
// ---------------------------------------------------------------------------

async function openCompareModal() {
  if (!state.sid) return;
  toast("Rendering Original vs. Edited & validating transparency...", "info");
  try {
    const res = await fetch(`/api/doc/${state.sid}/page/${state.currentPage}/compare?zoom=1.1`);
    if (!res.ok) throw new Error((await res.json()).detail || "Compare failed");
    const data = await res.json();

    $("compareOrigImg").src = data.original_url;
    $("compareEditImg").src = data.edited_url;
    $("compareDiffImg").src = data.diff_url;
    $("compareChangedPct").textContent = `${data.changed_percent}% changed`;

    const v = data.validation;
    const statusBox = $("compareWarningsBox");
    if (v.passed) {
      statusBox.className = "compare-status ok";
      statusBox.textContent = "PASSED: Transparency masks (SMask), layers, blend modes, and original page dimensions are preserved.";
    } else {
      statusBox.className = "compare-status warn";
      statusBox.textContent = "WARNINGS: " + v.warnings.join(" | ");
    }

    const o = v.original;
    const e = v.edited;
    const grid = $("transparencyDiagnosticsGrid");
    grid.innerHTML = `
      <div class="diag-item"><strong>Alpha / SMask Images</strong>${o.smask_image_count} → ${e.smask_image_count}</div>
      <div class="diag-item"><strong>Transparency Groups</strong>${o.transparency_group_count} → ${e.transparency_group_count}</div>
      <div class="diag-item"><strong>ExtGState Objects</strong>${o.extgstate_count} → ${e.extgstate_count}</div>
      <div class="diag-item"><strong>OCG Layers</strong>${o.ocg_layer_count} → ${e.ocg_layer_count}</div>
      <div class="diag-item"><strong>Fill Opacity (min)</strong>${o.min_fill_opacity} → ${e.min_fill_opacity}</div>
      <div class="diag-item"><strong>Stroke Opacity (min)</strong>${o.min_stroke_opacity} → ${e.min_stroke_opacity}</div>
      <div class="diag-item"><strong>Blend Modes</strong>${(e.blend_modes || []).join(", ") || "Normal"}</div>
      <div class="diag-item"><strong>Page Size</strong>${e.page_dims[0]?.width} × ${e.page_dims[0]?.height} pt</div>
    `;
    grid.classList.toggle("hidden", $("transparencyModeSelect").value !== "diagnostics");

    $("compareModal").classList.remove("hidden");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Image / Logo Overlay
// ---------------------------------------------------------------------------

async function handleImageUpload(file) {
  if (!file || !state.sid) return;
  const size = 140;
  const x0 = (state.pageWidthPt - size) / 2;
  const y0 = (state.pageHeightPt - size) / 2;
  const fd = new FormData();
  fd.append("file", file);

  try {
    const res = await fetch(
      `/api/doc/${state.sid}/add-image?page_index=${state.currentPage}&x0=${x0}&y0=${y0}&x1=${x0 + size}&y1=${y0 + size}`,
      { method: "POST", body: fd }
    );
    if (!res.ok) throw new Error((await res.json()).detail || "Image insert failed");
    updateDocControls(await res.json());
    buildThumbnails();
    await loadPage(state.currentPage);
    toast("Logo/Image added with alpha transparency!", "success");
  } catch (err) {
    toast(err.message, "error");
  }
}

// ---------------------------------------------------------------------------
// Undo / Redo / Export
// ---------------------------------------------------------------------------

async function doUndo() {
  if (!state.sid) return;
  const res = await fetch(`/api/doc/${state.sid}/undo`, { method: "POST" });
  const data = await res.json();
  updateDocControls(data.info);
  if (data.changed) {
    buildThumbnails();
    await loadPage(state.currentPage);
    toast("Undone", "info");
  }
}

async function doRedo() {
  if (!state.sid) return;
  const res = await fetch(`/api/doc/${state.sid}/redo`, { method: "POST" });
  const data = await res.json();
  updateDocControls(data.info);
  if (data.changed) {
    buildThumbnails();
    await loadPage(state.currentPage);
    toast("Redone", "info");
  }
}

// ---------------------------------------------------------------------------
// Event Wiring
// ---------------------------------------------------------------------------

function init() {
  $("pdfUpload").addEventListener("change", (e) => handlePdfUpload(e.target.files[0]));
  $("pdfUploadHero").addEventListener("change", (e) => handlePdfUpload(e.target.files[0]));
  $("imageUpload").addEventListener("change", (e) => handleImageUpload(e.target.files[0]));
  $("customFontUpload").addEventListener("change", (e) => handleCustomFontUpload(e.target.files[0]));
  $("customFontUploadTab").addEventListener("change", (e) => handleCustomFontUpload(e.target.files[0]));

  document.querySelectorAll(".tool-btn[data-tool]").forEach((btn) => {
    btn.addEventListener("click", () => setTool(btn.dataset.tool));
  });

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  $("showBoxesToggle").addEventListener("change", renderTextOverlay);
  $("showImageBoxesToggle").addEventListener("change", renderImageOverlay);

  // Smart Object filter chips
  document.querySelectorAll("#objectFilterChips .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.objectFilter = chip.dataset.filter;
      document.querySelectorAll("#objectFilterChips .chip").forEach((c) => {
        c.classList.toggle("active", c === chip);
      });
      renderImageOverlay();
      renderImagesInventory();
    });
  });

  // Region tool drag-to-select handlers
  pageWrapper.addEventListener("mousedown", (e) => {
    if (!state.sid || state.tool !== "region") return;
    e.preventDefault();
    const rect = pageImage.getBoundingClientRect();
    state.isDraggingRegion = true;
    state.dragStartPx = { x: e.clientX - rect.left, y: e.clientY - rect.top };
    drawBox.style.left = `${state.dragStartPx.x}px`;
    drawBox.style.top = `${state.dragStartPx.y}px`;
    drawBox.style.width = "0px";
    drawBox.style.height = "0px";
    drawBox.classList.remove("hidden");
  });

  window.addEventListener("mousemove", (e) => {
    if (!state.isDraggingRegion || !state.dragStartPx) return;
    const rect = pageImage.getBoundingClientRect();
    const curX = Math.max(0, Math.min(rect.width, e.clientX - rect.left));
    const curY = Math.max(0, Math.min(rect.height, e.clientY - rect.top));
    const x0 = Math.min(state.dragStartPx.x, curX);
    const y0 = Math.min(state.dragStartPx.y, curY);
    drawBox.style.left = `${x0}px`;
    drawBox.style.top = `${y0}px`;
    drawBox.style.width = `${Math.abs(curX - state.dragStartPx.x)}px`;
    drawBox.style.height = `${Math.abs(curY - state.dragStartPx.y)}px`;
  });

  window.addEventListener("mouseup", () => {
    if (!state.isDraggingRegion) return;
    state.isDraggingRegion = false;
    const rect = pageImage.getBoundingClientRect();
    const bx = parseFloat(drawBox.style.left) || 0;
    const by = parseFloat(drawBox.style.top) || 0;
    const bw = parseFloat(drawBox.style.width) || 0;
    const bh = parseFloat(drawBox.style.height) || 0;
    if (bw < 10 || bh < 10) {
      drawBox.classList.add("hidden");
      return;
    }
    const sx = state.pageWidthPt / rect.width;
    const sy = state.pageHeightPt / rect.height;
    state.customRegion = [
      +(bx * sx).toFixed(2),
      +(by * sy).toFixed(2),
      +((bx + bw) * sx).toFixed(2),
      +((by + bh) * sy).toFixed(2),
    ];
    $("regionCoordsLabel").textContent = `Box: ${Math.round(bw * sx)} × ${Math.round(bh * sy)} pt`;
    $("regionActionCard").classList.remove("hidden");
    switchTab("images");
  });

  $("regionDeepRemoveBtn").addEventListener("click", () => {
    if (state.customRegion) runDeepRemoveStamp(state.customRegion, true, true);
  });
  $("regionCutBtn").addEventListener("click", () => {
    if (state.customRegion) runSmartErase(state.customRegion, "transparent");
  });
  $("regionQrBtn").addEventListener("click", () => {
    if (state.customRegion) openRegionInQrStudio(state.customRegion);
  });
  $("regionExportBtn").addEventListener("click", () => {
    if (!state.customRegion) return;
    const [x0, y0, x1, y1] = state.customRegion;
    window.location.href = `/api/doc/${state.sid}/page/${state.currentPage}/region-export?x0=${x0}&y0=${y0}&x1=${x1}&y1=${y1}`;
  });
  $("regionClearBtn").addEventListener("click", clearAllSelections);

  pageWrapper.addEventListener("click", (e) => {
    if (!state.sid || state.tool === "region") return;
    const rect = pageImage.getBoundingClientRect();
    const pdfX = (e.clientX - rect.left) * (state.pageWidthPt / rect.width);
    const pdfY = (e.clientY - rect.top) * (state.pageHeightPt / rect.height);

    if (state.tool === "add-text") {
      openAddTextForm(pdfX, pdfY);
    } else if (state.tool === "qr" && !state.selectedQR) {
      const sz = parseFloat($("qrSizePt").value) || 90;
      applyQR([pdfX - sz / 2, pdfY - sz / 2, pdfX + sz / 2, pdfY + sz / 2]);
    } else {
      clearAllSelections();
    }
  });

  // Clicking empty viewport background around the page also cancels selection
  $("viewport").addEventListener("click", (e) => {
    if (e.target === $("viewport") || e.target === canvasStage) {
      clearAllSelections();
    }
  });

  $("applyTextEditBtn").addEventListener("click", () => applyTextEdit(false));
  $("deleteTextBtn").addEventListener("click", () => applyTextEdit(true));
  $("cancelEditBtn").addEventListener("click", closeEditForm);

  $("editTextContent").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      applyTextEdit(false);
    }
  });

  $("useBgColorToggle").addEventListener("change", () => {
    const on = $("useBgColorToggle").checked;
    $("solidBgWrap").classList.toggle("hidden", !on);
    $("bgTransparentPill").classList.toggle("hidden", on);
  });

  $("prevPageBtn").addEventListener("click", async () => {
    if (state.sid && state.currentPage > 0) await loadPage(state.currentPage - 1);
  });
  $("nextPageBtn").addEventListener("click", async () => {
    if (state.sid && state.docInfo && state.currentPage < state.docInfo.page_count - 1) {
      await loadPage(state.currentPage + 1);
    }
  });

  // Smooth Ctrl + Mouse Wheel Zoom inside the PDF viewport
  $("viewport").addEventListener(
    "wheel",
    async (e) => {
      if (!e.ctrlKey || !state.sid) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.2 : -0.2;
      const next = Math.max(0.6, Math.min(3.0, +(state.zoom + delta).toFixed(2)));
      if (next !== state.zoom) {
        state.zoom = next;
        await loadPage(state.currentPage);
      }
    },
    { passive: false }
  );

  $("zoomInBtn").addEventListener("click", async () => {
    state.zoom = Math.min(3.0, +(state.zoom + 0.25).toFixed(2));
    if (state.sid) await loadPage(state.currentPage);
  });

  $("zoomOutBtn").addEventListener("click", async () => {
    state.zoom = Math.max(0.6, +(state.zoom - 0.25).toFixed(2));
    if (state.sid) await loadPage(state.currentPage);
  });

  $("undoBtn").addEventListener("click", doUndo);
  $("redoBtn").addEventListener("click", doRedo);
  $("downloadBtn").addEventListener("click", openExportModal);
  $("healthBtn").addEventListener("click", openHealthModal);
  $("closeHealthBtn").addEventListener("click", () => $("healthModal").classList.add("hidden"));
  $("closeHealthBtn2").addEventListener("click", () => $("healthModal").classList.add("hidden"));
  $("closeExportBtn").addEventListener("click", () => $("exportModal").classList.add("hidden"));
  $("closeExportBtn2").addEventListener("click", () => $("exportModal").classList.add("hidden"));
  $("doExportCustomBtn").addEventListener("click", () => {
    if (!state.sid) return;
    const fn = encodeURIComponent($("exportFilename").value.trim());
    const pr = encodeURIComponent($("exportPageRange").value.trim());
    const cp = $("exportCompress").checked ? "true" : "false";
    window.location.href = `/api/doc/${state.sid}/export-custom?pages=${pr}&filename=${fn}&compress=${cp}`;
    $("exportModal").classList.add("hidden");
  });
  $("mergePdfUpload").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!f || !state.sid) return;
    const fd = new FormData();
    fd.append("file", f);
    try {
      const res = await fetch(`/api/doc/${state.sid}/pages/merge`, { method: "POST", body: fd });
      if (!res.ok) throw new Error((await res.json()).detail || "Merge failed");
      updateDocControls(await res.json());
      buildThumbnails();
      await loadPage(state.currentPage);
      toast(`Merged "${f.name}" successfully!`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
    e.target.value = "";
  });

  async function openHealthModal() {
    if (!state.sid) return;
    try {
      const res = await fetch(`/api/doc/${state.sid}/diagnostics`);
      if (!res.ok) throw new Error((await res.json()).detail || "Diagnostics failed");
      const data = await res.json();
      $("healthSummaryText").textContent = `${data.page_count} page(s) · ${data.counts.critical} critical · ${data.counts.warning} warning · ${data.counts.passed} passed`;
      const list = $("healthFindingsList");
      list.innerHTML = "";
      for (const f of data.findings) {
        const card = document.createElement("div");
        card.className = "wm-card";
        card.style.marginBottom = "8px";
        const color =
          f.severity === "critical" ? "#ef4444" :
          f.severity === "warning" ? "#f59e0b" :
          f.severity === "passed" ? "#10b981" : "#3b82f6";
        card.style.borderLeftColor = color;
        card.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong style="color:${color};text-transform:uppercase;font-size:11px;">${f.severity} · ${f.category}</strong>
            ${f.page >= 0 ? `<button class="btn btn-ghost btn-sm">Go to P.${f.page + 1}</button>` : ""}
          </div>
          <div style="font-weight:600;">${f.title}</div>
          <div class="muted">${f.detail}</div>
          ${f.suggestion ? `<div style="font-size:11px;color:#93c5fd;">Tip: ${f.suggestion}</div>` : ""}
        `;
        const goBtn = card.querySelector("button");
        if (goBtn) {
          goBtn.addEventListener("click", () => {
            $("healthModal").classList.add("hidden");
            loadPage(f.page);
          });
        }
        list.appendChild(card);
      }
      $("healthModal").classList.remove("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function openExportModal() {
    if (!state.sid || !state.docInfo) return;
    const base = state.docInfo.filename.replace(/\.pdf$/i, "");
    $("exportFilename").value = `${base}_edited.pdf`;
    $("exportPageRange").value = "";
    const box = $("exportPreflightBox");
    box.className = "compare-status ok";
    box.textContent = "Checking preflight status...";
    $("exportModal").classList.remove("hidden");
    try {
      const res = await fetch(`/api/doc/${state.sid}/diagnostics`);
      if (res.ok) {
        const d = await res.json();
        if (d.signatures > 0) {
          box.className = "compare-status warn";
          box.textContent = `Warning: ${d.signatures} digital signature(s) found. Editing may invalidate signatures.`;
        } else if (d.counts.warning > 0) {
          box.className = "compare-status warn";
          box.textContent = `Preflight: ${d.counts.warning} warning(s). Check Health dashboard if needed.`;
        } else {
          box.className = "compare-status ok";
          box.textContent = `Preflight passed (${d.page_count} page(s), transparency & vectors preserved).`;
        }
      }
    } catch (_) {}
  }
  $("themeToggleBtn").addEventListener("click", () => {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    document.documentElement.setAttribute("data-theme", isLight ? "dark" : "light");
    $("themeToggleBtn").textContent = isLight ? "☀" : "☾";
  });

  async function runPageOp(endpoint, body, msg) {
    if (!state.sid) return;
    try {
      const res = await fetch(`/api/doc/${state.sid}/pages/${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error((await res.json()).detail || "Page operation failed");
      const info = await res.json();
      updateDocControls(info);
      const nextIdx = Math.min(state.currentPage, info.page_count - 1);
      buildThumbnails();
      await loadPage(nextIdx);
      toast(msg, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("pgRotateBtn").addEventListener("click", () =>
    runPageOp("rotate", { page_index: state.currentPage, degrees: 90 }, "Page rotated 90°!")
  );
  $("pgDupBtn").addEventListener("click", () =>
    runPageOp("duplicate", { page_index: state.currentPage }, "Page duplicated!")
  );
  $("pgBlankBtn").addEventListener("click", () =>
    runPageOp("add-blank", { page_index: state.currentPage }, "Blank page inserted!")
  );
  $("pgDelBtn").addEventListener("click", () => {
    if (confirm(`Delete page ${state.currentPage + 1}? You can undo with Ctrl+Z.`)) {
      runPageOp("delete", { page_index: state.currentPage }, "Page deleted!");
    }
  });
  compareBtn.addEventListener("click", openCompareModal);
  $("closeCompareBtn").addEventListener("click", () => $("compareModal").classList.add("hidden"));
  $("closeCompareBtn2").addEventListener("click", () => $("compareModal").classList.add("hidden"));
  $("confirmExportBtn").addEventListener("click", () => {
    if (state.sid) window.location.href = `/api/doc/${state.sid}/download`;
    $("compareModal").classList.add("hidden");
  });
  $("transparencyModeSelect").addEventListener("change", (e) => {
    $("transparencyDiagnosticsGrid").classList.toggle("hidden", e.target.value !== "diagnostics");
  });

  $("detectQrBtn").addEventListener("click", detectQRsOnPage);
  $("applyQrBtn").addEventListener("click", () => applyQR());
  $("cancelQrReplaceBtn").addEventListener("click", cancelQrReplace);
  $("qrDataInput").addEventListener("input", updateQrPreview);
  $("qrTransparentBg").addEventListener("change", updateQrPreview);
  $("qrEcLevel").addEventListener("change", updateQrPreview);
  $("qrBorder").addEventListener("input", updateQrPreview);

  $("refreshLayersBtn").addEventListener("click", loadLayersPanel);
  $("mmLeft").addEventListener("click", () => moveSelectedLayers(-1, 0));
  $("mmRight").addEventListener("click", () => moveSelectedLayers(1, 0));
  $("mmUp").addEventListener("click", () => moveSelectedLayers(0, -1));
  $("mmDown").addEventListener("click", () => moveSelectedLayers(0, 1));
  $("mmClear").addEventListener("click", () => {
    state.multiSelectedLayerIds.clear();
    updateMultiMoveBar();
    renderLayerHighlights();
    loadLayersPanel();
  });
  $("adobeSpecCleanBtn").addEventListener("click", runAdobeSpecClean);
  $("wmRemoveAllBtn").addEventListener("click", () => {
    const txt = $("wmCustomText").value.trim();
    if (!txt) return toast("Enter the watermark text to remove.", "error");
    removeWatermarkItem({ kind: "text", value: txt, category: "user_watermark" }, "all");
  });
  $("wmRemovePageBtn").addEventListener("click", () => {
    const txt = $("wmCustomText").value.trim();
    if (!txt) return toast("Enter the watermark text to remove.", "error");
    removeWatermarkItem({ kind: "text", value: txt, category: "user_watermark" }, "page");
  });

  syncColorPair("editTextColor", "editTextColorHex");
  syncColorPair("solidBgColor", "solidBgHex");
  syncColorPair("qrFgColor", "qrFgHex");
  syncColorPair("qrBgColor", "qrBgHex");

  // Keyboard shortcuts
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      clearAllSelections();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
      if (document.activeElement.tagName !== "TEXTAREA" && document.activeElement.tagName !== "INPUT") {
        e.preventDefault();
        doUndo();
      }
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
      if (document.activeElement.tagName !== "TEXTAREA" && document.activeElement.tagName !== "INPUT") {
        e.preventDefault();
        doRedo();
      }
    }
  });

  // Drag & drop PDF anywhere
  document.body.addEventListener("dragover", (e) => e.preventDefault());
  document.body.addEventListener("drop", (e) => {
    e.preventDefault();
    const f = e.dataTransfer.files[0];
    if (f && f.name.toLowerCase().endsWith(".pdf")) handlePdfUpload(f);
  });

  updateQrPreview();
}

init();
