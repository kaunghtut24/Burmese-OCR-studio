"use strict";

/* ------------------------------------------------------------------ helpers */
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value; // Only used with trusted static icon markup.
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(value));
    }
  }
  appendChildren(node, children);
  return node;
}

function appendChildren(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) appendChildren(node, child);
    else if (child instanceof Node) node.appendChild(child);
    else node.appendChild(document.createTextNode(String(child)));
  }
}

const SVG_OPEN = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" aria-hidden="true">';
const ICONS = {
  check: `${SVG_OPEN}<path d="m5 12.5 4.5 4.5L19 7.5" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  alert: `${SVG_OPEN}<path d="M12 8v5m0 3v.1M10.3 3.9 2.6 17.2A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0Z" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  info: `${SVG_OPEN}<circle cx="12" cy="12" r="9" stroke="currentColor" stroke-width="1.9"/><path d="M12 11v5m0-8v.1" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`,
  copy: `${SVG_OPEN}<rect x="8" y="8" width="11" height="12" rx="2" stroke="currentColor" stroke-width="1.8"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h2" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>`,
  x: `${SVG_OPEN}<path d="M7 7l10 10M17 7 7 17" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`,
  trash: `${SVG_OPEN}<path d="M4.5 7h15M9.5 7V5.2c0-.7.5-1.2 1.2-1.2h2.6c.7 0 1.2.5 1.2 1.2V7M6.8 7l.8 11.2c.1.9.8 1.6 1.7 1.6h5.4c.9 0 1.6-.7 1.7-1.6L17.2 7M10 11v5M14 11v5" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  sparkle: `${SVG_OPEN}<path d="M11 3.5l1.8 4.7 4.7 1.8-4.7 1.8L11 16.5l-1.8-4.7L4.5 10l4.7-1.8L11 3.5ZM18.2 15.2l.8 2.1 2.1.8-2.1.8-.8 2.1-.8-2.1-2.1-.8 2.1-.8.8-2.1Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>`,
  undo: `${SVG_OPEN}<path d="M8.5 8.5 4 12l4.5 3.5M4.5 12H14a5 5 0 0 1 5 5v1" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  image: `${SVG_OPEN}<rect x="3.5" y="5" width="17" height="14" rx="2.5" stroke="currentColor" stroke-width="1.8"/><circle cx="8.5" cy="10" r="1.5" stroke="currentColor" stroke-width="1.6"/><path d="m4.5 17 4.8-4.2 3.2 2.8 2.4-2.2 4.6 4.1" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
};

function icon(name) {
  return h("span", { class: "icon", "aria-hidden": "true", html: ICONS[name] || "" });
}

/* ---------------------------------------------------------------- constants */
const POLL_MS = 650;
const SIDEBAR_STORAGE_KEY = "burmeseOcrStudio.sidebarCollapsed";
const TTS_VOICE_STORAGE_KEY = "burmeseOcrStudio.ttsVoice";
const ACTIVE = new Set(["queued", "processing"]);
const SUMMARY_KEYS = [
  "id", "filename", "size_bytes", "page_count", "status", "progress", "current_page",
  "pages_done", "pages_failed", "options", "created_at", "started_at", "finished_at",
  "cancel_requested", "warning", "error", "duration_ms", "chars",
];
const LANGUAGE_LABELS = { "mya+eng": "Burmese + English", mya: "Burmese", eng: "English" };
const LANGUAGE_DEFS = [
  { value: "mya+eng", label: "Burmese + English (recommended)", needs: ["mya", "eng"] },
  { value: "mya", label: "Burmese only", needs: ["mya"] },
  { value: "eng", label: "English only", needs: ["eng"] },
];
const ZOOM_LABELS = { 2: "Fast (2×)", 3: "Balanced (3×)", 4: "Small print (4×)" };
const ENGINE_FALLBACK = [
  {
    id: "tesseract",
    name: "Tesseract 5",
    short_label: "Tesseract",
    ready: false,
    issues: [],
    description: "Fast whole-page OCR using Tesseract. Language, layout and cleanup options apply.",
  },
  {
    id: "surya",
    name: "Surya Burmese (GGUF)",
    short_label: "Surya Burmese",
    ready: false,
    issues: [],
    description: "Layout- and table-aware full-page OCR for Burmese/Pali using the local Surya GGUF model via llama.cpp.",
  },
];
const PAGE_ZOOM_LEVELS = [0.75, 1, 1.25, 1.5, 2, 2.5, 3];
const PAGE_STATUS_LABELS = {
  pending: "Waiting",
  processing: "Reading…",
  done: "Text ready",
  error: "Needs attention",
  skipped: "Skipped",
};

const state = {
  health: null,
  healthError: null,
  healthRequestId: 0,
  jobs: [],
  selectedId: null,
  selected: null,
  drafts: new Map(),
  activePage: 0,
  pageZoom: 1,
  ttsVoice: "",
  ttsStatus: "idle",
  ttsAudio: null,
  ttsUrl: null,
  ttsAbort: null,
  ttsJobId: null,
  ttsPageIndex: null,
  pendingUploads: [],
  pollBusy: false,
  selectSeq: 0,
  lastPagesSignature: "",
  modalTrigger: null,
  pendingDeleteId: null,
  deleteBusy: false,
  sidebarCollapsed: readSidebarPreference(),
  aiSettings: null,
  aiSettingsError: null,
  aiSettingsBusy: false,
  aiTestBusy: false,
  aiRefining: false,
  aiAbortController: null,
  aiRefineJobId: null,
  aiRefineQueue: [],
  aiRefineTotal: 0,
  aiRefineCompleted: 0,
  aiBackups: new Map(),
  pendingRefineTarget: null,
  exportBusy: false,
};

function readSidebarPreference() {
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === "1";
  } catch (error) {
    return false;
  }
}

const els = {};
const EL_IDS = [
  "enginePill", "enginePillText", "setupButton", "engineBanner", "bannerTitle", "bannerText",
  "bannerRecheckBtn", "bannerSetupBtn", "intakePanel", "dropzone", "fileInput", "dropMeta",
  "optionsPanel", "optionsSummary", "optEngine", "engineHint", "optLanguages", "optZoom", "optPsm",
  "optCleanup", "optionsNote",
  "queueCount", "queueList", "queueEmpty", "resultPanel", "resultEmpty", "resultView",
  "resultTitle", "resultStatus", "resultStatusText", "resultMeta", "cancelJobBtn",
  "cancelJobLabel", "refineAllBtn", "aiSettingsBtn", "copyBtn", "markdownBtn",
  "downloadTxtBtn", "downloadMdBtn", "downloadPdfBtn", "downloadDocxBtn", "progressBox",
  "progressLabel", "progressValue", "progressTrack", "progressFill", "jobNotice", "pageNav",
  "prevPageBtn", "nextPageBtn", "pageNavLabel",
  "ttsControls", "ttsVoice", "ttsPlayBtn", "ttsPlayLabel", "ttsPlayIcon", "ttsStopIcon",
  "resultStats", "pagesContainer", "editHint", "toastRegion", "markdownModal", "markdownPreview",
  "mdCopyBtn", "mdDownloadBtn", "setupModal", "setupStatus", "setupRecheckBtn",
  "sidebarToggle", "sidebarToggleLabel",
  "aiSettingsModal", "aiBaseUrl", "aiApiKey", "aiClearKey", "aiClearKeyField", "aiModel",
  "aiModelList", "aiTemperature", "aiTimeout", "aiReasoningEffort", "aiInstruction", "aiSettingsStatus",
  "aiTestBtn", "aiSaveBtn",
  "aiRefineModal", "aiRefineTitle", "aiRefineSummary", "aiRefineScope", "aiRefineModel",
  "aiRefinePrivacy", "aiRefineInstruction", "aiRefineProgress", "aiRefineProgressText",
  "aiRefineStatus", "aiRefineCancelBtn", "aiRefineRunBtn",
  "confirmModal", "confirmText", "confirmCancelBtn", "confirmRemoveBtn",
];

/* -------------------------------------------------------------------- init */
async function init() {
  for (const id of EL_IDS) els[id] = document.getElementById(id);
  applySidebarState();
  bindEvents();
  updateOptionsSummary();
  await loadAISettings();
  await loadHealth();
  await loadJobs({ initial: true });
  window.setInterval(pollTick, POLL_MS);
}

function bindEvents() {
  els.sidebarToggle.addEventListener("click", toggleSidebar);
  els.setupButton.addEventListener("click", () => openSetupModal(els.setupButton));
  els.bannerSetupBtn.addEventListener("click", () => openSetupModal(els.bannerSetupBtn));
  els.bannerRecheckBtn.addEventListener("click", () => recheckEngine(els.bannerRecheckBtn));
  els.setupRecheckBtn.addEventListener("click", () => recheckEngine(els.setupRecheckBtn));

  els.dropzone.addEventListener("click", triggerFilePicker);
  els.dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      triggerFilePicker();
    }
  });
  els.fileInput.addEventListener("change", () => {
    const files = Array.from(els.fileInput.files || []);
    els.fileInput.value = "";
    handleFiles(files);
  });

  let dragDepth = 0;
  const hasFiles = (event) => Array.from(event.dataTransfer?.types || []).includes("Files");
  window.addEventListener("dragenter", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth += 1;
    els.dropzone.classList.add("is-dragover");
  });
  window.addEventListener("dragover", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
  });
  window.addEventListener("dragleave", (event) => {
    if (!hasFiles(event)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) els.dropzone.classList.remove("is-dragover");
  });
  window.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    dragDepth = 0;
    els.dropzone.classList.remove("is-dragover");
    handleFiles(Array.from(event.dataTransfer.files || []));
  });

  els.optEngine.addEventListener("change", () => {
    updateEngineOptions();
    updateOptionsSummary();
  });
  els.optLanguages.addEventListener("change", updateOptionsSummary);
  els.optZoom.addEventListener("change", updateOptionsSummary);

  els.queueList.addEventListener("click", onQueueClick);
  els.pagesContainer.addEventListener("input", onPageInput);
  els.pagesContainer.addEventListener("click", onPagesClick);
  els.prevPageBtn.addEventListener("click", () => stepPage(-1));
  els.nextPageBtn.addEventListener("click", () => stepPage(1));
  els.ttsPlayBtn.addEventListener("click", togglePageSpeech);
  els.ttsVoice.addEventListener("change", onTTSVoiceChange);
  window.addEventListener("resize", () => {
    const frame = els.pagesContainer.querySelector(".page-origin__frame");
    if (frame) updateOriginImageSize(frame);
  });

  els.cancelJobBtn.addEventListener("click", () => {
    if (state.selected) cancelJob(state.selected.id);
  });
  els.copyBtn.addEventListener("click", copyAllText);
  els.markdownBtn.addEventListener("click", () => openMarkdownModal(els.markdownBtn));
  els.downloadTxtBtn.addEventListener("click", () => downloadJob("txt"));
  els.downloadMdBtn.addEventListener("click", () => downloadJob("md"));
  els.downloadPdfBtn.addEventListener("click", () => exportFormatted("pdf"));
  els.downloadDocxBtn.addEventListener("click", () => exportFormatted("docx"));
  els.refineAllBtn.addEventListener("click", () => openRefineModal(els.refineAllBtn, { pageIndex: null }));
  els.aiSettingsBtn.addEventListener("click", () => openAISettingsModal(els.aiSettingsBtn));
  els.aiTestBtn.addEventListener("click", testAIConnection);
  els.aiSaveBtn.addEventListener("click", saveAISettings);
  els.aiRefineRunBtn.addEventListener("click", runAIRefine);
  els.aiRefineCancelBtn.addEventListener("click", () => {
    if (state.aiRefining) {
      stopAIRefine();
    } else {
      closeModal(els.aiRefineModal);
    }
  });
  els.aiSettingsModal.addEventListener("input", () => {
    if (!state.aiTestBusy && !state.aiSettingsBusy) hideFormStatus(els.aiSettingsStatus);
  });
  els.aiReasoningEffort.addEventListener("change", () => {
    els.aiReasoningEffort.dataset.userChosen = "1";
  });
  els.aiBaseUrl.addEventListener("input", () => {
    if (els.aiReasoningEffort.dataset.userChosen) return;
    const url = els.aiBaseUrl.value.trim();
    if (!url) return;
    els.aiReasoningEffort.value = isLocalProvider(url) ? "none" : "auto";
  });
  els.mdCopyBtn.addEventListener("click", () => {
    if (state.selected) copyText(buildMarkdown(state.selected), "Markdown copied.");
  });
  els.mdDownloadBtn.addEventListener("click", () => downloadJob("md"));
  els.confirmRemoveBtn.addEventListener("click", confirmDelete);

  document.addEventListener("click", (event) => {
    const copyButton = event.target.closest("[data-copy-text]");
    if (copyButton) {
      copyText(copyButton.dataset.copyText || "", "Command copied.");
      return;
    }
    const closeTrigger = event.target.closest("[data-close-modal]");
    if (closeTrigger) {
      const modal = closeTrigger.closest(".modal");
      if (modal) closeModal(modal);
    }
  });
  document.addEventListener("keydown", onDocumentKeydown);
}

/* ------------------------------------------------------------------ health */
async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (networkError) {
    if (networkError && networkError.name === "AbortError") throw networkError;
    const error = new Error("Can't reach the local server. Is the app still running?");
    error.status = 0;
    throw error;
  }
  const contentType = response.headers.get("content-type") || "";
  let data = null;
  if (contentType.includes("application/json")) {
    data = await response.json().catch(() => null);
  } else {
    data = await response.text().catch(() => null);
  }
  if (!response.ok) {
    let detail = data && typeof data === "object" && "detail" in data ? data.detail : data;
    if (Array.isArray(detail)) {
      detail = detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
    } else if (detail && typeof detail === "object") {
      detail = detail.message || JSON.stringify(detail);
    }
    const error = new Error(detail || `Request failed (${response.status}).`);
    error.status = response.status;
    throw error;
  }
  return data;
}

async function loadHealth({ announce = false } = {}) {
  const requestId = ++state.healthRequestId;
  try {
    const health = await api("/api/health");
    if (requestId !== state.healthRequestId) return;
    state.health = health;
    state.healthError = null;
    applyHealth();
    if (announce) {
      if (health.ready) toast("OCR engine is ready.", "success");
      else toast("OCR engine still needs setup — check the guide.", "error");
    }
  } catch (error) {
    if (requestId !== state.healthRequestId) return;
    state.health = null;
    state.healthError = error.message;
    applyHealth();
    if (announce) toast(`Could not check the OCR engine: ${error.message}`, "error");
  }
}

async function recheckEngine(button) {
  const original = button ? button.textContent : "";
  if (button) {
    button.disabled = true;
    button.textContent = "Checking…";
  }
  await loadHealth({ announce: true });
  if (button) {
    button.disabled = false;
    button.textContent = original || "Recheck";
  }
}

function applyHealth() {
  const health = state.health;
  const ready = Boolean(health && health.ready);

  if (!health) {
    els.enginePill.className = "pill pill--checking";
    els.enginePillText.textContent = "OCR engine offline";
    els.enginePill.title = state.healthError || "";
    els.engineBanner.hidden = false;
    els.bannerTitle.textContent = "Can't reach the local OCR service";
    els.bannerText.textContent = `${state.healthError || ""} Check that the app is still running, then recheck.`.trim();
  } else if (ready) {
    const readyEngines = engineDefs(health).filter((item) => item.ready);
    els.enginePill.className = "pill pill--ready";
    els.enginePillText.textContent = readyEngines.length > 1 ? "OCR engines ready" : "OCR engine ready";
    els.enginePill.title = readyEngines
      .map((item) =>
        item.id === "tesseract" && health.tesseract?.version
          ? `Tesseract ${health.tesseract.version}`
          : item.name,
      )
      .join(" · ");
    els.engineBanner.hidden = true;
  } else {
    els.enginePill.className = "pill pill--warn";
    els.enginePillText.textContent = "OCR setup needed";
    els.enginePill.title = unreadyEngineIssues(health).join(" ");
    els.engineBanner.hidden = false;
    els.bannerTitle.textContent = "OCR engine needs setup";
    const issues = unreadyEngineIssues(health);
    els.bannerText.textContent = `${issues.length ? issues.join(" ") : "No OCR engine is ready."} Follow the setup guide, then recheck.`;
  }

  const maxMb = health?.limits?.max_upload_mb || 100;
  els.dropzone.classList.toggle("dropzone--disabled", !ready);
  els.dropzone.setAttribute("aria-disabled", String(!ready));
  els.fileInput.disabled = !ready;
  els.dropMeta.textContent = ready
    ? `PDF only · up to ${maxMb} MB each`
    : health
      ? "OCR engine not ready — click for setup steps"
      : "Checking OCR engine…";

  els.optZoom.disabled = !ready;
  els.optPsm.disabled = !ready;
  els.optCleanup.disabled = !ready;
  populateEngines(health, ready);
  populateLanguages(health, ready);
  updateEngineOptions();
  populateTTSVoices(health);
  updateTTSControls();
  renderSetupStatus();
}

function engineDefs(health = state.health) {
  const defs = Array.isArray(health?.engines) ? health.engines : null;
  return defs && defs.length ? defs : ENGINE_FALLBACK;
}

function engineDef(id, health = state.health) {
  const defs = engineDefs(health);
  return defs.find((item) => item.id === id) || defs[0] || ENGINE_FALLBACK[0];
}

function unreadyEngineIssues(health) {
  const issues = [];
  for (const def of engineDefs(health)) {
    if (def.ready) continue;
    for (const issue of def.issues || []) {
      if (issue && !issues.includes(issue)) issues.push(issue);
    }
  }
  if (!issues.length && health?.issues?.length) return health.issues;
  return issues;
}

function populateEngines(health, ready) {
  const defs = engineDefs(health);
  const previous = els.optEngine.value;
  const fragment = document.createDocumentFragment();
  const available = [];
  for (const def of defs) {
    const enabled = Boolean(def.ready) && ready;
    if (enabled) available.push(def.id);
    let label = def.name || def.id;
    if (!enabled) label += " — setup needed";
    else if (def.id === "surya") label += " — layout & tables";
    fragment.appendChild(h("option", { value: def.id, text: label, disabled: !enabled }));
  }
  els.optEngine.replaceChildren(fragment);
  let desired = previous;
  if (!available.includes(desired)) {
    desired = available.includes("tesseract") ? "tesseract" : (available[0] || "tesseract");
  }
  els.optEngine.value = desired;
  els.optEngine.disabled = available.length === 0;
  updateEngineOptions();
}

function updateEngineOptions() {
  const engine = els.optEngine.value || "tesseract";
  const isTesseract = engine === "tesseract";
  const health = state.health;
  const ready = Boolean(health && health.ready);
  const tessDef = engineDef("tesseract", health);
  const selectedDef = engineDef(engine, health);
  const toggleField = (element, visible) => {
    const wrapper = element?.closest(".field, .switch-field");
    if (wrapper) wrapper.hidden = !visible;
  };
  toggleField(els.optLanguages, isTesseract);
  toggleField(els.optPsm, isTesseract);
  toggleField(els.optCleanup, isTesseract);
  toggleField(els.optZoom, true);
  if (els.optionsNote) els.optionsNote.hidden = !isTesseract;

  els.optZoom.disabled = !ready;
  const tessEnabled = ready && Boolean(tessDef?.ready);
  els.optLanguages.disabled = !isTesseract || !tessEnabled;
  els.optPsm.disabled = !isTesseract || !tessEnabled;
  els.optCleanup.disabled = !isTesseract || !tessEnabled;

  if (els.engineHint) {
    let hint = selectedDef?.description || "";
    if (selectedDef && !selectedDef.ready && selectedDef.issues?.length) {
      hint = `${hint} ${selectedDef.issues.join(" ")}`;
    } else if (!health) {
      hint = "Checking available OCR engines…";
    }
    els.engineHint.textContent = hint;
  }
  updateOptionsSummary();
}

function populateLanguages(health, ready) {
  const allowed = new Set(health?.allowed?.languages || []);
  const installed = new Set(health?.tessdata?.languages || []);
  const previous = els.optLanguages.value;
  const fragment = document.createDocumentFragment();
  for (const def of LANGUAGE_DEFS) {
    const enabled = allowed.has(def.value);
    let label = def.label;
    if (!enabled) {
      const missing = def.needs.filter((lang) => !installed.has(lang));
      label += missing.length ? ` — ${missing.join(" + ")} data missing` : " — unavailable";
    }
    fragment.appendChild(h("option", { value: def.value, text: label, disabled: !enabled }));
  }
  els.optLanguages.replaceChildren(fragment);
  let desired = previous;
  if (!allowed.has(desired)) desired = health?.defaults?.languages || "mya+eng";
  if (!allowed.has(desired)) desired = "mya+eng";
  els.optLanguages.value = desired;
  updateEngineOptions();
}

function updateOptionsSummary() {
  const engine = els.optEngine?.value || "tesseract";
  const zoom = ZOOM_LABELS[els.optZoom.value] || "Balanced (3×)";
  if (engine === "tesseract") {
    const lang = LANGUAGE_LABELS[els.optLanguages.value] || "Burmese + English";
    els.optionsSummary.textContent = `${lang} · ${zoom}`;
  } else {
    const def = engineDef(engine);
    els.optionsSummary.textContent = `${def?.short_label || def?.name || "Surya"} · ${zoom}`;
  }
}

/* ---------------------------------------------------------------- sidebar */
function applySidebarState() {
  if (!els.intakePanel || !els.sidebarToggle) return;
  const collapsed = Boolean(state.sidebarCollapsed);
  const workspace = els.intakePanel.closest(".workspace");
  if (workspace) workspace.classList.toggle("is-sidebar-collapsed", collapsed);
  els.intakePanel.hidden = collapsed;
  if (collapsed) els.intakePanel.setAttribute("aria-hidden", "true");
  else els.intakePanel.removeAttribute("aria-hidden");
  els.sidebarToggle.classList.toggle("is-collapsed", collapsed);
  els.sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
  const label = collapsed ? "Show sidebar" : "Hide sidebar";
  const accessible = collapsed ? "Show upload and queue sidebar" : "Hide upload and queue sidebar";
  els.sidebarToggleLabel.textContent = label;
  els.sidebarToggle.title = label;
  els.sidebarToggle.setAttribute("aria-label", accessible);
}

function toggleSidebar() {
  state.sidebarCollapsed = !state.sidebarCollapsed;
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, state.sidebarCollapsed ? "1" : "0");
  } catch (error) {
    /* localStorage can be unavailable in private modes; collapsing still works. */
  }
  applySidebarState();
  const focusTarget = state.sidebarCollapsed
    ? els.sidebarToggle
    : els.intakePanel.querySelector("#dropzone") || els.sidebarToggle;
  if (focusTarget) focusTarget.focus({ preventScroll: true });
}

function triggerFilePicker() {
  if (!state.health) {
    toast("Still checking the OCR engine — try again in a moment.", "info");
    return;
  }
  if (!state.health.ready) {
    openSetupModal(els.setupButton);
    return;
  }
  els.fileInput.click();
}

/* ------------------------------------------------------------------- setup */
function renderSetupStatus() {
  const health = state.health;
  const ready = Boolean(health && health.ready);
  const wrap = h("div", { class: `setup-status ${ready ? "is-ready" : "is-warn"}` });

  const row = (key, value, textStyle = false) =>
    h(
      "div",
      { class: "setup-status__row" },
      h("span", { class: "setup-status__key", text: key }),
      h("span", { class: `setup-status__val${textStyle ? " setup-status__val--text" : ""}`, text: value }),
    );

  wrap.appendChild(
    h(
      "div",
      { class: "setup-status__head" },
      icon(ready ? "check" : "alert"),
      ready ? "OCR engine is ready" : health ? "OCR engine needs attention" : "Checking the OCR engine…",
      h(
        "span",
        { class: `pill ${ready ? "pill--ready" : "pill--warn"}` },
        h("span", { class: "pill__dot", "aria-hidden": "true" }),
        ready ? "Ready" : "Setup needed",
      ),
    ),
  );

  if (!health) {
    wrap.appendChild(
      row(
        "Status",
        state.healthError ? `Could not reach the local service: ${state.healthError}` : "Contacting the local server…",
        true,
      ),
    );
    els.setupStatus.replaceChildren(wrap);
    return;
  }

  const tesseract = health.tesseract || {};
  const tessdata = health.tessdata || {};
  const languages = tessdata.languages || [];
  wrap.appendChild(
    row(
      "Tesseract",
      tesseract.available
        ? `${tesseract.version || "Installed"}${tesseract.path ? ` · ${tesseract.path}` : ""}`
        : "Not found",
    ),
  );
  wrap.appendChild(row("Language data", tessdata.dir ? String(tessdata.dir) : "No tessdata directory found"));

  let languagesText;
  if (tessdata.has_burmese && tessdata.has_english) {
    languagesText = `Burmese (mya) + English (eng) available · ${languages.length} languages installed`;
  } else if (tessdata.has_burmese) {
    languagesText = "Burmese (mya) available · English (eng) missing";
  } else if (tessdata.has_english) {
    languagesText = "English (eng) available · Burmese (mya) missing";
  } else if (languages.length) {
    languagesText = `mya and eng missing (found: ${languages.slice(0, 8).join(", ")}${languages.length > 8 ? ", …" : ""})`;
  } else {
    languagesText = "No languages found";
  }
  wrap.appendChild(row("Languages", languagesText, true));

  const surya = health.surya || {};
  let suryaText;
  if (surya.ready) {
    const parts = ["Ready"];
    if (surya.package_version) parts.push(`surya-ocr ${surya.package_version}`);
    if (surya.llama_server?.path) parts.push(surya.llama_server.path);
    suryaText = parts.join(" · ");
  } else {
    suryaText = (surya.issues || []).join(" ") || "Not installed";
  }
  wrap.appendChild(row("Surya (optional)", suryaText, true));

  if (!ready) {
    const issues = unreadyEngineIssues(health);
    if (issues.length) wrap.appendChild(row("What's missing", issues.join(" "), true));
  }
  if (health.warnings?.length) wrap.appendChild(row("Note", health.warnings.join(" "), true));

  els.setupStatus.replaceChildren(wrap);
}

function openSetupModal(trigger) {
  renderSetupStatus();
  openModal(els.setupModal, trigger || els.setupButton);
}

/* ------------------------------------------------------------- AI settings */
async function loadAISettings() {
  try {
    state.aiSettings = await api("/api/ai/settings");
    state.aiSettingsError = null;
  } catch (error) {
    state.aiSettings = null;
    state.aiSettingsError = error.message;
  }
  updateAIButtons();
}

function aiConfigured() {
  return Boolean(state.aiSettings && state.aiSettings.configured);
}

function updateAIButtons() {
  if (!els.aiSettingsBtn) return;
  const configured = aiConfigured();
  els.aiSettingsBtn.classList.toggle("is-configured", configured);
  const settingsTitle = configured
    ? `AI provider: ${state.aiSettings.model}`
    : "Connect an AI provider";
  els.aiSettingsBtn.title = settingsTitle;
  els.aiSettingsBtn.setAttribute("aria-label", settingsTitle);
  if (els.refineAllBtn) {
    els.refineAllBtn.title = configured
      ? `Refine finished pages with ${state.aiSettings.model}`
      : "Connect an AI provider to refine with AI";
  }
}

function setFormStatus(element, message, kind = "info") {
  if (!element) return;
  if (!message) {
    hideFormStatus(element);
    return;
  }
  element.textContent = message;
  element.className = `form-status form-status--${kind}`;
  element.hidden = false;
}

function hideFormStatus(element) {
  if (!element) return;
  element.hidden = true;
  element.textContent = "";
  element.className = "form-status";
}

function setBusyButton(button, busy, busyText) {
  if (!button) return;
  if (busy) {
    if (!button.dataset.idleText) button.dataset.idleText = button.textContent;
    button.textContent = busyText;
    button.disabled = true;
  } else {
    if (button.dataset.idleText) button.textContent = button.dataset.idleText;
    button.disabled = false;
  }
}

function fillAISettingsForm() {
  const settings = state.aiSettings || {
    base_url: "",
    model: "",
    temperature: 0.1,
    timeout_seconds: 120,
    reasoning_effort: "auto",
    instruction: "",
    has_api_key: false,
    api_key_hint: "",
  };
  els.aiBaseUrl.value = settings.base_url || "";
  els.aiApiKey.value = "";
  els.aiApiKey.placeholder = settings.has_api_key
    ? `Saved key (${settings.api_key_hint || "••••"}) — leave blank to keep`
    : "sk-… (leave blank for local models)";
  els.aiClearKey.checked = false;
  els.aiClearKeyField.hidden = !settings.has_api_key;
  els.aiModel.value = settings.model || "";
  els.aiTemperature.value = settings.temperature ?? 0.1;
  els.aiTimeout.value = settings.timeout_seconds ?? 120;
  els.aiReasoningEffort.value = settings.reasoning_effort || "auto";
  if (settings.base_url && settings.model) {
    els.aiReasoningEffort.dataset.userChosen = "1";
  } else {
    delete els.aiReasoningEffort.dataset.userChosen;
  }
  els.aiInstruction.value = settings.instruction || "";
  els.aiModelList.replaceChildren();
}

function openAISettingsModal(trigger) {
  fillAISettingsForm();
  hideFormStatus(els.aiSettingsStatus);
  openModal(els.aiSettingsModal, trigger || els.aiSettingsBtn);
}

function readAISettingsForm() {
  const payload = {
    base_url: els.aiBaseUrl.value.trim(),
    model: els.aiModel.value.trim(),
    temperature: Number(els.aiTemperature.value),
    timeout_seconds: Number(els.aiTimeout.value),
    reasoning_effort: els.aiReasoningEffort.value || "auto",
    instruction: els.aiInstruction.value.trim(),
    clear_api_key: els.aiClearKey.checked,
  };
  const key = els.aiApiKey.value.trim();
  if (key) payload.api_key = key;
  return payload;
}

async function testAIConnection() {
  if (state.aiTestBusy) return;
  const payload = readAISettingsForm();
  if (!payload.base_url) {
    setFormStatus(els.aiSettingsStatus, "Enter the provider base URL first.", "error");
    els.aiBaseUrl.focus();
    return;
  }
  state.aiTestBusy = true;
  setBusyButton(els.aiTestBtn, true, "Testing…");
  els.aiSaveBtn.disabled = true;
  setFormStatus(els.aiSettingsStatus, "Contacting the provider…", "info");
  try {
    const result = await api("/api/ai/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const models = Array.isArray(result.models) ? result.models : [];
    els.aiModelList.replaceChildren(
      ...models.map((id) => h("option", { value: id })),
    );
    if (!els.aiModel.value.trim() && models.length) {
      els.aiModel.value = models[0];
    }
    const kind = result.model_available === false ? "info" : "success";
    let message = result.message || "Connected.";
    if (models.length && !els.aiModel.value.trim()) {
      message += " Pick a model from the suggestions.";
    }
    setFormStatus(els.aiSettingsStatus, message, kind);
  } catch (error) {
    setFormStatus(els.aiSettingsStatus, error.message, "error");
  } finally {
    state.aiTestBusy = false;
    setBusyButton(els.aiTestBtn, false);
    els.aiSaveBtn.disabled = state.aiSettingsBusy;
  }
}

async function saveAISettings() {
  if (state.aiSettingsBusy) return;
  const payload = readAISettingsForm();
  if (Boolean(payload.base_url) !== Boolean(payload.model)) {
    setFormStatus(
      els.aiSettingsStatus,
      payload.base_url
        ? "Enter a model name as well, or clear the base URL to disconnect."
        : "Enter the provider base URL as well, or clear the model to disconnect.",
      "error",
    );
    (payload.base_url ? els.aiModel : els.aiBaseUrl).focus();
    return;
  }
  state.aiSettingsBusy = true;
  setBusyButton(els.aiSaveBtn, true, "Saving…");
  els.aiTestBtn.disabled = true;
  hideFormStatus(els.aiSettingsStatus);
  try {
    const updated = await api("/api/ai/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    state.aiSettings = updated;
    state.aiSettingsError = null;
    updateAIButtons();
    const pending = state.pendingRefineTarget;
    state.pendingRefineTarget = null;
    fillAISettingsForm();
    closeModal(els.aiSettingsModal, !pending);
    toast(
      updated.configured
        ? `AI provider saved — ${updated.model}.`
        : "AI settings saved. Add a base URL and model when you are ready to refine.",
      "success",
    );
    if (pending && updated.configured) {
      openRefineModal(els.refineAllBtn, { pageIndex: pending.pageIndex });
    }
  } catch (error) {
    setFormStatus(els.aiSettingsStatus, error.message, "error");
  } finally {
    state.aiSettingsBusy = false;
    setBusyButton(els.aiSaveBtn, false);
    els.aiTestBtn.disabled = state.aiTestBusy;
  }
}

/* -------------------------------------------------------------- AI refine */
function safeHost(url) {
  try {
    return new URL(url).host;
  } catch (error) {
    return url || "the configured provider";
  }
}

function isLocalProvider(url) {
  try {
    let host = new URL(url).hostname.toLowerCase();
    if (host.startsWith("[") && host.endsWith("]")) host = host.slice(1, -1);
    if (
      host === "localhost" ||
      host === "127.0.0.1" ||
      host === "::1" ||
      host === "0.0.0.0" ||
      host.endsWith(".localhost") ||
      host.endsWith(".local")
    ) {
      return true;
    }
    if (/^(127|10|169\.254|0)\./.test(host)) return true;
    if (/^192\.168\./.test(host)) return true;
    if (/^172\.(1[6-9]|2\d|3[01])\./.test(host)) return true;
    if (/^f[cd][0-9a-f]{2}:/.test(host) || /^fe80:/.test(host)) return true;
    return false;
  } catch (error) {
    return false;
  }
}

function updateRefineScopeText(job, queue) {
  const labels = queue.map((index) => `Page ${job.pages[index]?.page ?? index + 1}`);
  if (!labels.length) {
    els.aiRefineScope.textContent = "All selected pages refined";
    return;
  }
  const shown = labels.length <= 8
    ? labels.join(", ")
    : `${labels.slice(0, 8).join(", ")} +${labels.length - 8} more`;
  els.aiRefineScope.textContent = shown;
}

function openRefineModal(trigger, { pageIndex = null } = {}) {
  const job = state.selected;
  if (!job) return;
  const refineable = [];
  job.pages.forEach((page, index) => {
    if (page.status === "done" && getPageValue(job, index).trim()) refineable.push(index);
  });
  let targets;
  if (pageIndex !== null && pageIndex !== undefined) {
    const wanted = Number(pageIndex);
    if (!refineable.includes(wanted)) {
      toast("That page has no finished text to refine yet.", "info");
      return;
    }
    targets = [wanted];
  } else {
    targets = refineable;
  }
  if (!targets.length) {
    toast("Finish at least one page with text before refining with AI.", "info");
    return;
  }

  if (!aiConfigured()) {
    state.pendingRefineTarget = { pageIndex: pageIndex ?? null };
    toast("Connect an AI provider first — then the refine dialog opens.", "info");
    openAISettingsModal(els.aiSettingsBtn);
    return;
  }

  state.aiRefineJobId = job.id;
  state.aiRefineQueue = targets.slice();
  state.aiRefineTotal = targets.length;
  state.aiRefineCompleted = 0;
  state.aiRefining = false;
  state.aiAbortController = null;

  const model = state.aiSettings.model || "AI model";
  els.aiRefineTitle.textContent =
    targets.length === 1
      ? `Refine page ${job.pages[targets[0]].page} with AI`
      : `Refine ${targets.length} pages with AI`;
  els.aiRefineSummary.textContent = "Correct Burmese and English OCR text with your instruction, then review it side by side.";
  els.aiRefineModel.textContent = model;
  updateRefineScopeText(job, targets);
  const host = safeHost(state.aiSettings.base_url);
  els.aiRefinePrivacy.textContent = isLocalProvider(state.aiSettings.base_url)
    ? `Sends page text only to your local provider at ${host}. The PDF and page images stay on this computer.`
    : `Sends page text only to ${host} (${model}). The PDF and page images stay on this computer.`;
  els.aiRefineInstruction.value =
    state.aiSettings.instruction ||
    "Correct OCR errors in Burmese and English, fix spelling, character shapes, spacing, and punctuation, and keep the original meaning and layout.";
  els.aiRefineInstruction.disabled = false;
  els.aiRefineProgress.hidden = true;
  els.aiRefineProgressText.textContent = "";
  hideFormStatus(els.aiRefineStatus);
  els.aiRefineCancelBtn.disabled = false;
  els.aiRefineCancelBtn.textContent = "Cancel";
  els.aiRefineRunBtn.disabled = false;
  els.aiRefineRunBtn.textContent =
    targets.length === 1
      ? `Refine page ${job.pages[targets[0]].page}`
      : `Refine ${targets.length} pages`;
  openModal(els.aiRefineModal, trigger || els.refineAllBtn);
}

function stopAIRefine() {
  if (!state.aiRefining || !state.aiAbortController) return;
  els.aiRefineCancelBtn.disabled = true;
  els.aiRefineCancelBtn.textContent = "Stopping…";
  state.aiAbortController.abort();
}

async function runAIRefine() {
  if (state.aiRefining) return;
  const job = state.selected;
  if (!job || state.aiRefineJobId !== job.id || !state.aiRefineQueue.length) {
    closeModal(els.aiRefineModal);
    return;
  }
  const instruction = els.aiRefineInstruction.value.trim() || state.aiSettings?.instruction || "";
  const controller = new AbortController();
  state.aiRefining = true;
  state.aiAbortController = controller;
  els.aiRefineInstruction.disabled = true;
  els.aiRefineRunBtn.disabled = true;
  els.aiRefineRunBtn.textContent = "Refining…";
  els.aiRefineCancelBtn.disabled = false;
  els.aiRefineCancelBtn.textContent = "Stop";
  hideFormStatus(els.aiRefineStatus);
  els.aiRefineProgress.hidden = false;

  let applied = 0;
  let failure = null;
  let aborted = false;

  try {
    while (state.aiRefineQueue.length) {
      if (controller.signal.aborted) {
        aborted = true;
        break;
      }
      const index = state.aiRefineQueue[0];
      const page = job.pages[index];
      if (!page) {
        state.aiRefineQueue.shift();
        state.aiRefineCompleted += 1;
        continue;
      }
      const currentText = getPageValue(job, index);
      if (!currentText.trim()) {
        state.aiRefineQueue.shift();
        state.aiRefineCompleted += 1;
        continue;
      }
      els.aiRefineProgressText.textContent = `Refining page ${page.page} with ${state.aiSettings?.model || "the AI model"}… (${state.aiRefineCompleted + 1} of ${state.aiRefineTotal})`;
      try {
        const result = await api("/api/ai/refine", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ text: currentText, instruction }),
          signal: controller.signal,
        });
        if (controller.signal.aborted) {
          aborted = true;
          break;
        }
        const refined = typeof result?.text === "string" ? result.text : "";
        if (!refined.trim()) throw new Error("The AI provider returned empty text.");
        if (refined !== currentText) {
          const key = draftKey(job.id, index);
          state.aiBackups.set(key, currentText);
          if (refined === (page.text || "")) state.drafts.delete(key);
          else state.drafts.set(key, refined);
        }
        applied += 1;
        state.aiRefineQueue.shift();
        state.aiRefineCompleted += 1;
      } catch (error) {
        if ((error && error.name === "AbortError") || controller.signal.aborted) {
          aborted = true;
          break;
        }
        failure = { page, error };
        break;
      }
    }
  } finally {
    state.aiRefining = false;
    state.aiAbortController = null;
    els.aiRefineInstruction.disabled = false;
    els.aiRefineProgress.hidden = true;
    els.aiRefineProgressText.textContent = "";
    if (applied > 0) {
      state.lastPagesSignature = "";
      renderResult({ forcePages: true });
    }
    updateRefineScopeText(job, state.aiRefineQueue);

    if (aborted) {
      if (!els.aiRefineModal.hidden) closeModal(els.aiRefineModal, false);
      els.aiRefineCancelBtn.disabled = false;
      els.aiRefineCancelBtn.textContent = "Cancel";
      els.aiRefineRunBtn.disabled = false;
      toast(
        applied > 0
          ? `Stopped. ${applied} page${applied === 1 ? "" : "s"} refined — review before exporting.`
          : "AI refinement stopped.",
        "info",
      );
      return;
    }

    if (failure) {
      const remaining = state.aiRefineQueue.length;
      els.aiRefineCancelBtn.disabled = false;
      els.aiRefineCancelBtn.textContent = "Cancel";
      els.aiRefineRunBtn.disabled = false;
      els.aiRefineRunBtn.textContent =
        remaining > 1 ? `Retry ${remaining} pages` : `Retry page ${failure.page.page}`;
      els.aiRefineTitle.textContent = "Refine with AI";
      setFormStatus(
        els.aiRefineStatus,
        `Page ${failure.page.page} failed: ${failure.error.message}${
          applied > 0
            ? ` (${applied} page${applied === 1 ? "" : "s"} already refined)`
            : ""
        }`,
        "error",
      );
      toast(`AI refinement failed on page ${failure.page.page}.`, "error", 6500);
      return;
    }

    state.aiRefineQueue = [];
    closeModal(els.aiRefineModal, false);
    els.aiRefineCancelBtn.disabled = false;
    els.aiRefineCancelBtn.textContent = "Cancel";
    els.aiRefineRunBtn.disabled = false;
    if (applied > 0) {
      toast(
        `Refined ${applied} page${applied === 1 ? "" : "s"} with AI. Review the changes and use Undo AI if needed.`,
        "success",
        5600,
      );
    } else {
      toast("No pages needed refinement.", "info");
    }
  }
}

function undoAIForPage(index) {
  const job = state.selected;
  if (!job) return;
  const page = job.pages[index];
  if (!page) return;
  const key = draftKey(job.id, index);
  if (!state.aiBackups.has(key)) return;
  const previous = state.aiBackups.get(key);
  state.aiBackups.delete(key);
  if (!previous || previous === (page.text || "")) state.drafts.delete(key);
  else state.drafts.set(key, previous);
  state.lastPagesSignature = "";
  renderResult({ forcePages: true });
  toast(`Reverted page ${page.page} to its text before AI refinement.`, "info");
}

/* -------------------------------------------------------------------- jobs */
async function loadJobs({ initial = false } = {}) {
  try {
    const data = await api("/api/jobs?limit=200");
    state.jobs = data.jobs || [];
    renderQueue();
    if (initial) {
      const preferred = state.jobs.find((job) => ACTIVE.has(job.status)) || state.jobs[0];
      if (preferred) await selectJob(preferred.id);
      else renderResult();
    } else if (state.selectedId && !state.jobs.some((job) => job.id === state.selectedId)) {
      state.selectedId = null;
      state.selected = null;
      state.activePage = 0;
      renderResult();
    }
  } catch (error) {
    toast(`Could not load the queue: ${error.message}`, "error");
    if (initial) renderResult();
  }
}

async function selectJob(id, { fromQueue = false } = {}) {
  if (!id) return;
  const token = ++state.selectSeq;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(id)}`);
    if (token !== state.selectSeq) return;
    const changed = state.selectedId !== job.id;
    if (changed && state.ttsStatus !== "idle") stopTTS();
    state.selectedId = job.id;
    state.selected = job;
    if (changed) {
      state.activePage = 0;
      state.pageZoom = 1;
      state.lastPagesSignature = "";
    }
    upsertSummary(job);
    renderQueue();
    renderResult({ forcePages: changed });
    if (fromQueue && window.innerWidth <= 940) {
      els.resultPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  } catch (error) {
    if (token !== state.selectSeq) return;
    if (error.status === 404) {
      toast("That job no longer exists.", "error");
      state.jobs = state.jobs.filter((job) => job.id !== id);
      if (state.selectedId === id) {
        state.selectedId = null;
        state.selected = null;
      }
      renderQueue();
      const next = state.jobs[0];
      if (next) await selectJob(next.id);
      else renderResult();
    } else {
      toast(error.message, "error");
    }
  }
}

function queueStatus(job) {
  if (job.status === "queued") return { label: "Queued", cls: "queued" };
  if (job.status === "processing") {
    if (job.cancel_requested) return { label: "Stopping…", cls: "processing" };
    const page = Math.min(Math.max(1, Number(job.current_page) || 1), job.page_count || 1);
    return { label: `Page ${page}/${job.page_count || "?"}`, cls: "processing" };
  }
  if (job.status === "completed") return { label: "Done", cls: "completed" };
  if (job.status === "failed") return { label: "Failed", cls: "failed" };
  return { label: "Cancelled", cls: "cancelled" };
}

function renderQueue() {
  const total = state.jobs.length + state.pendingUploads.length;
  els.queueCount.textContent = String(total);
  els.queueEmpty.hidden = total > 0;

  const fragment = document.createDocumentFragment();
  for (const pending of state.pendingUploads) fragment.appendChild(renderPendingUpload(pending));
  for (const job of state.jobs) fragment.appendChild(renderQueueCard(job));
  els.queueList.replaceChildren(fragment);
}

function renderPendingUpload(item) {
  return h(
    "div",
    { class: "queue-card" },
    h(
      "div",
      { class: "queue-card__main" },
      h("span", { class: "queue-card__icon", "aria-hidden": "true", text: "PDF" }),
      h(
        "span",
        { class: "queue-card__body" },
        h("span", { class: "queue-card__name", text: item.name, title: item.name }),
        h("span", { class: "queue-card__meta" }, h("span", { text: `${formatBytes(item.size)} · Uploading…` })),
      ),
    ),
    h(
      "div",
      { class: "queue-card__side" },
      h(
        "span",
        { class: "queue-card__status queue-card__status--uploading" },
        h("span", { class: "mini-spinner", "aria-hidden": "true" }),
        "Uploading",
      ),
    ),
  );
}

function renderQueueCard(job) {
  const selected = job.id === state.selectedId;
  const status = queueStatus(job);
  const side = [];

  side.push(
    h(
      "span",
      { class: `queue-card__status queue-card__status--${status.cls}` },
      h("span", { class: "mini-dot", "aria-hidden": "true" }),
      status.label,
    ),
  );

  if (ACTIVE.has(job.status)) {
    side.push(
      h(
        "button",
        {
          type: "button",
          class: "icon-btn icon-btn--sm icon-btn--danger",
          "data-action": "cancel",
          "data-job-id": job.id,
          title: job.cancel_requested ? "Stopping after the current page" : "Cancel OCR",
          "aria-label": `Cancel OCR for ${job.filename}`,
          disabled: Boolean(job.cancel_requested),
        },
        icon("x"),
      ),
    );
  } else {
    side.push(
      h(
        "button",
        {
          type: "button",
          class: "icon-btn icon-btn--sm icon-btn--danger",
          "data-action": "delete",
          "data-job-id": job.id,
          title: "Remove from history",
          "aria-label": `Remove ${job.filename} from history`,
        },
        icon("trash"),
      ),
    );
  }

  const card = h(
    "article",
    { class: `queue-card${selected ? " is-selected" : ""}` },
    h(
      "button",
      {
        type: "button",
        class: "queue-card__main",
        "data-action": "select",
        "data-job-id": job.id,
        "aria-current": selected ? "true" : null,
      },
      h("span", { class: "queue-card__icon", "aria-hidden": "true", text: "PDF" }),
      h(
        "span",
        { class: "queue-card__body" },
        h("span", { class: "queue-card__name", text: job.filename, title: job.filename }),
        h(
          "span",
          { class: "queue-card__meta" },
          h("span", { text: `${job.page_count} page${job.page_count === 1 ? "" : "s"}` }),
          h("span", { class: "queue-card__dot", "aria-hidden": "true" }),
          h("span", {
            text:
              (job.options?.engine || "tesseract") === "surya"
                ? "Surya"
                : LANGUAGE_LABELS[job.options?.languages] || job.options?.languages || "OCR",
          }),
        ),
      ),
    ),
    h("div", { class: "queue-card__side" }, side),
  );

  if (ACTIVE.has(job.status)) {
    const percent = Math.max(0, Math.min(100, Number(job.progress) || 0));
    card.appendChild(
      h(
        "div",
        { class: "queue-card__progress", "aria-hidden": "true" },
        h("span", { style: `width:${percent}%` }),
      ),
    );
  }
  return card;
}

function onQueueClick(event) {
  const button = event.target.closest("button");
  if (!button) return;
  const { action, jobId } = button.dataset;
  if (!jobId) return;
  if (action === "select") selectJob(jobId, { fromQueue: true });
  else if (action === "cancel") cancelJob(jobId);
  else if (action === "delete") deleteJob(jobId, button);
}

function summaryFromJob(job) {
  const summary = {};
  for (const key of SUMMARY_KEYS) summary[key] = job[key];
  return summary;
}

function upsertSummary(job) {
  const summary = summaryFromJob(job);
  const index = state.jobs.findIndex((item) => item.id === job.id);
  if (index >= 0) state.jobs[index] = summary;
  else state.jobs.push(summary);
  state.jobs.sort(
    (a, b) =>
      String(b.created_at || "").localeCompare(String(a.created_at || "")) ||
      String(b.id || "").localeCompare(String(a.id || "")),
  );
}

async function pollTick() {
  if (state.pollBusy || document.hidden) return;
  const selectedActive = Boolean(state.selected && ACTIVE.has(state.selected.status));
  const anyActive = state.jobs.some((job) => ACTIVE.has(job.status));
  if (!selectedActive && !anyActive) return;

  state.pollBusy = true;
  try {
    if (selectedActive) {
      const id = state.selected.id;
      try {
        const job = await api(`/api/jobs/${encodeURIComponent(id)}`);
        if (state.selectedId === id) {
          state.selected = job;
          upsertSummary(job);
          renderResult();
          renderQueue();
        }
      } catch (error) {
        if (error.status === 404) {
          state.selectedId = null;
          state.selected = null;
          state.jobs = state.jobs.filter((job) => job.id !== id);
          renderQueue();
          renderResult();
          const next = state.jobs[0];
          if (next) await selectJob(next.id);
          return;
        }
        // A transient polling error is ignored; the next tick retries.
      }
    }

    if (state.jobs.some((job) => ACTIVE.has(job.status))) {
      const data = await api("/api/jobs?limit=200");
      state.jobs = data.jobs || [];
      renderQueue();
    }
  } catch (error) {
    // Network hiccup while polling — retry on the next tick.
  } finally {
    state.pollBusy = false;
  }
}

async function cancelJob(jobId) {
  const job = state.selected?.id === jobId ? state.selected : state.jobs.find((item) => item.id === jobId);
  if (!job || !ACTIVE.has(job.status) || job.cancel_requested) return;
  try {
    const updated = await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
    upsertSummary(updated);
    if (state.selectedId === jobId) state.selected = updated;
    renderQueue();
    if (state.selectedId === jobId) renderResult();
    toast(
      updated.status === "cancelled" ? "OCR cancelled." : "Stopping after the current page…",
      "info",
    );
  } catch (error) {
    toast(error.message, "error");
    if (error.status === 409 || error.status === 404) {
      const data = await api("/api/jobs?limit=200").catch(() => null);
      if (data) {
        state.jobs = data.jobs || [];
        renderQueue();
        if (state.selectedId) await selectJob(state.selectedId);
      }
    }
  }
}

function deleteJob(jobId, trigger) {
  const job = state.selected?.id === jobId ? state.selected : state.jobs.find((item) => item.id === jobId);
  if (!job || ACTIVE.has(job.status)) return;
  state.pendingDeleteId = jobId;
  els.confirmText.replaceChildren(
    document.createTextNode("Remove "),
    h("strong", { text: `“${job.filename}”` }),
    document.createTextNode(
      " and its extracted text from this computer? This can’t be undone.",
    ),
  );
  openModal(els.confirmModal, trigger || document.activeElement);
}

async function confirmDelete() {
  const jobId = state.pendingDeleteId;
  if (!jobId || state.deleteBusy) return;
  state.deleteBusy = true;
  els.confirmRemoveBtn.disabled = true;
  els.confirmRemoveBtn.textContent = "Removing…";
  try {
    await api(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
    closeModal(els.confirmModal, false);
    await removeLocalJob(jobId);
    toast("Removed from local history.", "info");
  } catch (error) {
    if (error.status === 404) {
      closeModal(els.confirmModal, false);
      await removeLocalJob(jobId);
      toast("That job was already gone.", "info");
    } else {
      toast(error.message, "error");
    }
  } finally {
    state.deleteBusy = false;
    els.confirmRemoveBtn.disabled = false;
    els.confirmRemoveBtn.textContent = "Remove from history";
  }
}

async function removeLocalJob(jobId) {
  state.jobs = state.jobs.filter((item) => item.id !== jobId);
  for (const key of Array.from(state.drafts.keys())) {
    if (key.startsWith(`${jobId}:`)) state.drafts.delete(key);
  }
  for (const key of Array.from(state.aiBackups.keys())) {
    if (key.startsWith(`${jobId}:`)) state.aiBackups.delete(key);
  }
  const wasSelected = state.selectedId === jobId;
  if (wasSelected) {
    if (state.ttsStatus !== "idle") stopTTS();
    state.selectedId = null;
    state.selected = null;
    state.activePage = 0;
    state.lastPagesSignature = "";
  }
  if (state.pendingDeleteId === jobId) state.pendingDeleteId = null;
  renderQueue();
  if (wasSelected) {
    const next = state.jobs.find((item) => ACTIVE.has(item.status)) || state.jobs[0];
    if (next) await selectJob(next.id);
    else renderResult({ forcePages: true });
  }
  const focusTarget = els.queueList.querySelector(".queue-card.is-selected .queue-card__main") || els.dropzone;
  if (focusTarget) focusTarget.focus({ preventScroll: true });
}

/* ------------------------------------------------------------------ result */
function statusMeta(job) {
  if (job.status === "queued") return { label: "Queued", cls: "pill--queued" };
  if (job.status === "processing") {
    return job.cancel_requested
      ? { label: "Cancelling…", cls: "pill--processing" }
      : { label: "Reading…", cls: "pill--processing" };
  }
  if (job.status === "completed") return { label: "Completed", cls: "pill--completed" };
  if (job.status === "failed") return { label: "Failed", cls: "pill--failed" };
  return { label: "Cancelled", cls: "pill--cancelled" };
}

function resultMetaText(job) {
  const engine = job.options?.engine || "tesseract";
  const lang = LANGUAGE_LABELS[job.options?.languages] || job.options?.languages || "OCR";
  const zoom = ZOOM_LABELS[job.options?.zoom] || `${job.options?.zoom || 3}×`;
  return [
    `${job.page_count} page${job.page_count === 1 ? "" : "s"}`,
    formatBytes(job.size_bytes),
    engine === "surya" ? "Surya Burmese" : lang,
    zoom,
  ].join(" · ");
}

function draftKey(jobId, index) {
  return `${jobId}:${index}`;
}

function getPageValue(job, index) {
  const key = draftKey(job.id, index);
  if (state.drafts.has(key)) return state.drafts.get(key);
  return job.pages[index]?.text || "";
}

function hasExportableText(job) {
  return job.pages.some((page, index) => page.status === "done" && getPageValue(job, index).trim().length > 0);
}

function countDoneChars(job) {
  let total = 0;
  job.pages.forEach((page, index) => {
    if (page.status === "done") total += getPageValue(job, index).length;
  });
  return total;
}

function updateExportControls(job) {
  const enabled = hasExportableText(job);
  els.copyBtn.disabled = !enabled;
  els.markdownBtn.disabled = !enabled;
  els.downloadTxtBtn.disabled = !enabled;
  els.downloadMdBtn.disabled = !enabled;
  els.downloadPdfBtn.disabled = !enabled || state.exportBusy;
  els.downloadDocxBtn.disabled = !enabled || state.exportBusy;
  els.refineAllBtn.disabled = !enabled;
  els.editHint.hidden = !job.pages.some((page) => page.status === "done");
  updateAIButtons();
}

function renderResult({ forcePages = false } = {}) {
  const job = state.selected;
  if (!job) {
    els.resultEmpty.hidden = false;
    els.resultView.hidden = true;
    state.lastPagesSignature = "";
    return;
  }

  if (
    !Number.isInteger(state.activePage) ||
    state.activePage < 0 ||
    state.activePage >= job.pages.length
  ) {
    state.activePage = 0;
    state.pageZoom = 1;
  }

  els.resultEmpty.hidden = true;
  els.resultView.hidden = false;

  els.resultTitle.textContent = job.filename;
  els.resultTitle.title = job.filename;
  els.resultMeta.textContent = resultMetaText(job);

  const status = statusMeta(job);
  els.resultStatus.className = `pill ${status.cls}`;
  els.resultStatusText.textContent = status.label;

  const active = ACTIVE.has(job.status);
  els.cancelJobBtn.hidden = !active;
  els.cancelJobBtn.disabled = Boolean(job.cancel_requested);
  els.cancelJobLabel.textContent = job.cancel_requested ? "Cancelling…" : "Cancel OCR";
  updateExportControls(job);

  updateProgressBox(job);
  updateNotice(job);
  renderPageNav(job);
  updateStats(job);

  const pagesSignature = [
    job.id,
    state.activePage,
    job.cancel_requested ? "1" : "0",
    ...job.pages.map((page) => `${page.status}:${page.error || ""}`),
  ].join("|");
  if (forcePages || pagesSignature !== state.lastPagesSignature) {
    state.lastPagesSignature = pagesSignature;
    renderPages(job);
  }
  updateTTSControls();
}

function updateProgressBox(job) {
  const active = ACTIVE.has(job.status);
  els.progressBox.hidden = !active;
  if (!active) return;

  const queued = job.status === "queued";
  const cancelling = Boolean(job.cancel_requested);
  els.progressBox.classList.toggle("is-waiting", queued);
  els.progressBox.classList.toggle("is-cancelling", cancelling && !queued);
  els.progressTrack.classList.toggle("is-indeterminate", queued);

  const percent = Math.max(0, Math.min(100, Number(job.progress) || 0));
  els.progressFill.style.width = queued ? "0%" : `${percent}%`;
  els.progressTrack.setAttribute("aria-valuenow", queued ? "0" : String(Math.round(percent)));

  if (queued) {
    els.progressLabel.textContent = "Queued — waiting for the current file to finish";
    els.progressValue.textContent = "Waiting";
  } else if (cancelling) {
    els.progressLabel.textContent = "Stopping after the current page…";
    els.progressValue.textContent = `${Math.round(percent)}%`;
  } else {
    const current = Math.min(Math.max(1, Number(job.current_page) || 1), job.page_count || 1);
    els.progressLabel.textContent = `Reading page ${current} of ${job.page_count}…`;
    els.progressValue.textContent = `${Math.round(percent)}%`;
  }
}

function updateNotice(job) {
  let kind = "";
  let title = "";
  let body = "";
  const doneCount = job.pages.filter((page) => page.status === "done").length;

  if (job.status === "failed") {
    kind = "error";
    title = "OCR failed";
    body = job.error || "The engine could not read this PDF.";
  } else if (job.status === "completed" && job.warning) {
    kind = "warning";
    title = "Partly completed";
    body = job.warning;
  } else if (job.status === "cancelled") {
    kind = "muted";
    title = "OCR cancelled";
    body = doneCount > 0 ? "Finished pages are still available below." : "No pages were processed.";
  }

  if (!kind) {
    els.jobNotice.hidden = true;
    els.jobNotice.className = "notice";
    els.jobNotice.replaceChildren();
    return;
  }
  els.jobNotice.className = `notice notice--${kind}`;
  els.jobNotice.replaceChildren(h("strong", { text: title }), document.createTextNode(body));
  els.jobNotice.hidden = false;
}

function renderPageNav(job) {
  const total = job.pages.length;
  els.pageNav.hidden = total <= 1;
  const index = Math.min(Math.max(0, Number(state.activePage) || 0), Math.max(0, total - 1));
  const page = job.pages[index];
  const label = `Page ${page?.page ?? index + 1} of ${job.page_count || total}`;
  els.pageNavLabel.textContent = label;
  els.prevPageBtn.disabled = index <= 0;
  els.nextPageBtn.disabled = index >= total - 1;
  if (index > 0) {
    const prevPage = job.pages[index - 1];
    const title = `Previous page — Page ${prevPage.page} (←)`;
    els.prevPageBtn.title = title;
    els.prevPageBtn.setAttribute("aria-label", `Previous page, go to page ${prevPage.page}`);
  } else {
    els.prevPageBtn.title = "Already on the first page";
    els.prevPageBtn.setAttribute("aria-label", "Previous page");
  }
  if (index < total - 1) {
    const nextPage = job.pages[index + 1];
    const title = `Next page — Page ${nextPage.page} (→)`;
    els.nextPageBtn.title = title;
    els.nextPageBtn.setAttribute("aria-label", `Next page, go to page ${nextPage.page}`);
  } else {
    els.nextPageBtn.title = "Already on the last page";
    els.nextPageBtn.setAttribute("aria-label", "Next page");
  }
}

function stepPage(delta) {
  const job = state.selected;
  if (!job || job.pages.length <= 1) return false;
  const current = Number.isInteger(state.activePage) ? state.activePage : 0;
  const next = Math.min(Math.max(0, current + delta), job.pages.length - 1);
  if (next === current) return false;
  if (state.ttsStatus !== "idle") stopTTS();
  state.activePage = next;
  renderResult();
  // Keep the active page card visible when navigating from a scrolled review area.
  els.pagesContainer.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return true;
}

function updateStats(job) {
  const chars = countDoneChars(job);
  const done = job.pages.filter((page) => page.status === "done").length;
  const failed = job.pages.filter((page) => page.status === "error").length;
  const parts = [
    `${formatNumber(chars)} character${chars === 1 ? "" : "s"}`,
    `${done}/${job.page_count} page${job.page_count === 1 ? "" : "s"} ready`,
  ];
  if (failed > 0) parts.push(`${failed} failed`);
  if (job.status === "completed" && job.duration_ms != null) {
    parts.push(`read in ${formatDuration(job.duration_ms)}`);
  }
  els.resultStats.textContent = parts.join(" · ");
}

function renderPages(job) {
  const focused = document.activeElement;
  let focusInfo = null;
  if (focused && focused.classList?.contains("page-text") && els.pagesContainer.contains(focused)) {
    focusInfo = {
      index: focused.dataset.pageIndex,
      start: focused.selectionStart,
      end: focused.selectionEnd,
      scrollTop: focused.scrollTop,
    };
  }

  const index = Math.min(Math.max(0, Number(state.activePage) || 0), job.pages.length - 1);
  const page = job.pages[index];
  if (!page) {
    els.pagesContainer.replaceChildren();
    return;
  }
  const card = renderPageCard(job, page, index);
  els.pagesContainer.replaceChildren(card);
  const frame = card.querySelector(".page-origin__frame");
  if (frame) updateOriginZoomControls(frame);

  for (const textarea of els.pagesContainer.querySelectorAll(".page-text")) autoGrow(textarea);

  if (focusInfo && focusInfo.index === String(index)) {
    const target = els.pagesContainer.querySelector(`.page-text[data-page-index="${focusInfo.index}"]`);
    if (target) {
      target.focus({ preventScroll: true });
      try {
        target.setSelectionRange(focusInfo.start, focusInfo.end);
      } catch (error) {
        /* ignore */
      }
      target.scrollTop = focusInfo.scrollTop;
    }
  }
}

function renderSkeleton(label, spinning) {
  return h(
    "div",
    { class: "page-placeholder" },
    h(
      "div",
      { class: "page-placeholder__label" },
      spinning ? h("span", { class: "spinner", "aria-hidden": "true" }) : null,
      label,
    ),
    h(
      "div",
      { "aria-hidden": "true" },
      h("div", { class: "skeleton-line" }),
      h("div", { class: "skeleton-line" }),
      h("div", { class: "skeleton-line" }),
      h("div", { class: "skeleton-line" }),
    ),
  );
}

function pageImageUrl(job, index) {
  return `/api/jobs/${encodeURIComponent(job.id)}/pages/${index}/image?dpi=150`;
}

function zoomPercentLabel(zoom) {
  return Math.abs(zoom - 1) < 0.001 ? "Fit" : `${Math.round(zoom * 100)}%`;
}

function updateOriginImageSize(frame) {
  const img = frame?.querySelector(".page-origin__img");
  const scroll = frame?.querySelector(".page-origin__scroll");
  if (!img || !scroll || !img.complete || !img.naturalWidth) return;
  const pad = 18;
  const availWidth = Math.max(40, scroll.clientWidth - pad);
  const availHeight = Math.max(40, scroll.clientHeight - pad);
  const fit = Math.min(availWidth / img.naturalWidth, availHeight / img.naturalHeight);
  const zoom = Number(state.pageZoom) || 1;
  img.style.width = `${Math.max(1, Math.round(img.naturalWidth * fit * zoom))}px`;
  img.style.height = `${Math.max(1, Math.round(img.naturalHeight * fit * zoom))}px`;
}

function updateOriginZoomControls(frame) {
  if (!frame) return;
  const zoom = Number(state.pageZoom) || 1;
  const label = frame.querySelector(".page-origin__zoom-label");
  if (label) label.textContent = zoomPercentLabel(zoom);
  const currentIndex = PAGE_ZOOM_LEVELS.reduce(
    (best, level, index) =>
      Math.abs(level - zoom) < Math.abs(PAGE_ZOOM_LEVELS[best] - zoom) ? index : best,
    0,
  );
  const loaded = frame.classList.contains("is-loaded");
  for (const button of frame.querySelectorAll("[data-zoom-action]")) {
    const action = button.dataset.zoomAction;
    let disabled = !loaded;
    if (action === "in") disabled = disabled || currentIndex >= PAGE_ZOOM_LEVELS.length - 1;
    else if (action === "out") disabled = disabled || currentIndex <= 0;
    else if (action === "fit") disabled = disabled || Math.abs(zoom - 1) < 0.001;
    button.disabled = disabled;
  }
  updateOriginImageSize(frame);
}

function changeOriginZoom(action) {
  const frame = els.pagesContainer.querySelector(".page-origin__frame");
  if (!frame) return;
  const current = Number(state.pageZoom) || 1;
  const currentIndex = PAGE_ZOOM_LEVELS.reduce(
    (best, level, index) =>
      Math.abs(level - current) < Math.abs(PAGE_ZOOM_LEVELS[best] - current) ? index : best,
    0,
  );
  let nextIndex = currentIndex;
  if (action === "in") nextIndex = Math.min(PAGE_ZOOM_LEVELS.length - 1, currentIndex + 1);
  else if (action === "out") nextIndex = Math.max(0, currentIndex - 1);
  else if (action === "fit") nextIndex = PAGE_ZOOM_LEVELS.indexOf(1);
  if (nextIndex < 0) nextIndex = 0;
  if (nextIndex === currentIndex && action !== "fit") return;
  state.pageZoom = PAGE_ZOOM_LEVELS[nextIndex] ?? 1;
  updateOriginZoomControls(frame);
}

function renderPageOrigin(job, page, index) {
  const url = pageImageUrl(job, index);
  const frame = h("div", { class: "page-origin__frame" });
  const loading = h(
    "div",
    { class: "page-origin__loading", role: "status" },
    h("span", { class: "spinner", "aria-hidden": "true" }),
    h("span", { text: "Loading original scan…" }),
  );
  const error = h(
    "div",
    { class: "page-origin__error" },
    h("strong", { text: "Original page preview unavailable" }),
    h("span", { text: "The extracted text is still editable." }),
  );
  const zoomControls = h(
    "div",
    {
      class: "page-origin__zoom",
      role: "group",
      "aria-label": `Zoom original page ${page.page}`,
    },
    h(
      "button",
      {
        type: "button",
        class: "zoom-btn",
        "data-zoom-action": "out",
        title: "Zoom out",
        "aria-label": "Zoom out original page",
      },
      "−",
    ),
    h("span", { class: "page-origin__zoom-label", "aria-live": "polite", text: zoomPercentLabel(state.pageZoom) }),
    h(
      "button",
      {
        type: "button",
        class: "zoom-btn",
        "data-zoom-action": "in",
        title: "Zoom in",
        "aria-label": "Zoom in original page",
      },
      "+",
    ),
    h(
      "button",
      {
        type: "button",
        class: "zoom-btn zoom-btn--fit",
        "data-zoom-action": "fit",
        title: "Fit original page to window",
        "aria-label": "Fit original page to window",
      },
      "Fit",
    ),
  );
  const img = h("img", {
    class: "page-origin__img",
    alt: `Original scan of page ${page.page} from ${job.filename}`,
    decoding: "async",
    draggable: "false",
  });
  img.addEventListener("load", () => {
    frame.classList.add("is-loaded");
    frame.classList.remove("is-error");
    updateOriginZoomControls(frame);
  });
  img.addEventListener("error", () => {
    frame.classList.add("is-error");
    frame.classList.remove("is-loaded");
    updateOriginZoomControls(frame);
  });
  const link = h(
    "a",
    {
      class: "page-origin__link",
      href: url,
      target: "_blank",
      rel: "noopener",
      title: `Open original page ${page.page} in a new tab`,
      "aria-label": `Open original page ${page.page} of ${job.filename} at full size in a new tab`,
    },
    img,
  );
  const scroll = h("div", { class: "page-origin__scroll" }, link);
  frame.append(loading, error, zoomControls, scroll);
  img.src = url;

  return h(
    "figure",
    { class: "page-origin" },
    frame,
    h(
      "figcaption",
      { class: "page-origin__cap" },
      h("span", { class: "page-origin__cap-label", text: "Original page" }),
      h("span", { class: "page-origin__cap-hint", text: "Click image for full size · zoom above" }),
    ),
  );
}

function renderPageCard(job, page, index) {
  const status = page.status || "pending";
  const key = draftKey(job.id, index);
  const card = h("article", {
    class: "page-card",
    "data-status": status,
    "data-page-index": index,
  });

  const head = h(
    "header",
    { class: "page-card__head" },
    h(
      "div",
      { class: "page-card__title" },
      h("span", { class: "page-card__label", text: `Page ${page.page}` }),
      h("span", { class: "page-card__state", text: PAGE_STATUS_LABELS[status] || status }),
    ),
  );

  if (status === "done") {
    const actions = h("div", { class: "page-card__actions" });
    actions.appendChild(
      h(
        "button",
        {
          type: "button",
          class: "page-action page-action--ai",
          "data-action": "refine-page",
          "data-page-index": index,
          title: `Refine page ${page.page} with AI`,
          "aria-label": `Refine page ${page.page} with AI`,
        },
        icon("sparkle"),
        h("span", { class: "page-action__label", text: "Refine" }),
      ),
    );
    if (state.aiBackups.has(key)) {
      actions.appendChild(
        h(
          "button",
          {
            type: "button",
            class: "page-action page-action--undo",
            "data-action": "undo-ai",
            "data-page-index": index,
            title: `Revert page ${page.page} to its text before AI refinement`,
            "aria-label": `Undo AI refinement on page ${page.page}`,
          },
          icon("undo"),
          h("span", { class: "page-action__label", text: "Undo AI" }),
        ),
      );
    }
    actions.appendChild(
      h(
        "button",
        {
          type: "button",
          class: "icon-btn icon-btn--sm",
          "data-action": "copy-page",
          "data-page-index": index,
          title: `Copy page ${page.page}`,
          "aria-label": `Copy text from page ${page.page}`,
        },
        icon("copy"),
      ),
    );
    head.appendChild(actions);
  }
  card.appendChild(head);

  if (status === "done") {
    const value = getPageValue(job, index);
    const textarea = h("textarea", {
      class: "page-text",
      "data-page-index": index,
      lang: "my",
      spellcheck: "false",
      placeholder: "No text was detected on this page. You can type or paste corrections here.",
      "aria-label": `Extracted text for page ${page.page}`,
    });
    textarea.value = value;

    const edited = state.drafts.has(key);
    const baseNote = page.duration_ms != null ? `Read in ${formatDuration(page.duration_ms)}` : "";
    const note = [baseNote, edited ? "edited" : ""].filter(Boolean).join(" · ");
    const footer = h(
      "footer",
      { class: "page-card__foot" },
      h("span", {
        class: "page-chars",
        text: `${formatNumber(value.length)} character${value.length === 1 ? "" : "s"}`,
      }),
      h("span", { class: "page-note", text: note }),
    );

    card.appendChild(
      h(
        "div",
        { class: "page-review" },
        renderPageOrigin(job, page, index),
        h("div", { class: "page-editor" }, textarea, footer),
      ),
    );
  } else if (status === "pending") {
    card.appendChild(renderSkeleton(`Waiting in queue for page ${page.page}…`, false));
  } else if (status === "processing") {
    const engineName = job.options?.engine === "surya" ? "Surya" : "Tesseract";
    const label = job.cancel_requested
      ? "Finishing this page before stopping…"
      : `Reading this page with ${engineName}…`;
    card.appendChild(renderSkeleton(label, true));
  } else if (status === "error") {
    card.appendChild(
      h(
        "div",
        { class: "page-error" },
        h("strong", { text: "Could not read this page" }),
        page.error || "OCR failed on this page.",
      ),
    );
    if (page.duration_ms != null) {
      card.appendChild(
        h(
          "footer",
          { class: "page-card__foot" },
          h("span", { text: `Attempted in ${formatDuration(page.duration_ms)}` }),
        ),
      );
    }
  } else {
    card.appendChild(
      h("div", {
        class: "page-skipped",
        text: "This page was not processed because OCR was cancelled.",
      }),
    );
  }

  return card;
}

function autoGrow(textarea) {
  // The single-page review uses a fixed, internally scrollable editor pane.
  textarea.style.height = "";
  textarea.style.overflowY = "auto";
}

function onPageInput(event) {
  const textarea = event.target.closest("textarea.page-text");
  if (!textarea || !state.selected) return;
  const job = state.selected;
  const index = Number(textarea.dataset.pageIndex);
  const page = job.pages[index];
  if (!page) return;

  const key = draftKey(job.id, index);
  if (textarea.value === (page.text || "")) state.drafts.delete(key);
  else state.drafts.set(key, textarea.value);
  // Manual edits after an AI run become the new baseline; don't let Undo AI erase them.
  if (state.aiBackups.has(key)) {
    state.aiBackups.delete(key);
    const card = textarea.closest(".page-card");
    const undoButton = card?.querySelector('[data-action="undo-ai"]');
    if (undoButton) undoButton.remove();
  }
  autoGrow(textarea);

  const card = textarea.closest(".page-card");
  if (card) {
    const chars = card.querySelector(".page-chars");
    if (chars) {
      chars.textContent = `${formatNumber(textarea.value.length)} character${textarea.value.length === 1 ? "" : "s"}`;
    }
    const note = card.querySelector(".page-note");
    if (note) {
      const base = page.duration_ms != null ? `Read in ${formatDuration(page.duration_ms)}` : "";
      const edited = state.drafts.has(key);
      note.textContent = [base, edited ? "edited" : ""].filter(Boolean).join(" · ");
    }
  }

  updateStats(job);
  updateExportControls(job);
  updateTTSControls();
}

function onPagesClick(event) {
  if (!state.selected) return;
  const zoomButton = event.target.closest("[data-zoom-action]");
  if (zoomButton) {
    if (!zoomButton.disabled) changeOriginZoom(zoomButton.dataset.zoomAction);
    return;
  }
  const refineButton = event.target.closest('[data-action="refine-page"]');
  if (refineButton) {
    const index = Number(refineButton.dataset.pageIndex);
    if (Number.isInteger(index) && state.selected.pages[index]) {
      openRefineModal(refineButton, { pageIndex: index });
    }
    return;
  }
  const undoButton = event.target.closest('[data-action="undo-ai"]');
  if (undoButton) {
    const index = Number(undoButton.dataset.pageIndex);
    if (Number.isInteger(index)) undoAIForPage(index);
    return;
  }
  const button = event.target.closest('[data-action="copy-page"]');
  if (!button) return;
  const index = Number(button.dataset.pageIndex);
  const page = state.selected.pages[index];
  if (!page) return;
  const text = getPageValue(state.selected, index);
  if (!text.trim()) {
    toast(`Page ${page.page} has no text to copy yet.`, "info");
    return;
  }
  copyText(text, `Page ${page.page} copied.`);
}

/* --------------------------------------------------------------------- TTS */
function readTTSVoicePreference() {
  try {
    return window.localStorage.getItem(TTS_VOICE_STORAGE_KEY) || "";
  } catch (error) {
    return "";
  }
}

function saveTTSVoicePreference(voice) {
  try {
    if (voice) window.localStorage.setItem(TTS_VOICE_STORAGE_KEY, voice);
  } catch (error) {
    /* localStorage can be unavailable in private modes. */
  }
}

function populateTTSVoices(health) {
  const tts = health?.tts || {};
  const voices = Array.isArray(tts.voices) ? tts.voices : [];
  const previous = state.ttsVoice || els.ttsVoice.value || readTTSVoicePreference();
  const fragment = document.createDocumentFragment();
  for (const voice of voices) {
    fragment.appendChild(h("option", { value: voice, text: voice }));
  }
  els.ttsVoice.replaceChildren(fragment);
  let desired = voices.includes(previous) ? previous : "";
  if (!desired && voices.includes(tts.default_voice)) desired = tts.default_voice;
  if (!desired) desired = voices[0] || "";
  els.ttsVoice.value = desired;
  state.ttsVoice = desired;
  els.ttsVoice.disabled = !(tts.ready && voices.length);
  els.ttsControls.hidden = !(tts.ready && voices.length);
}

function updateTTSControls() {
  if (!els.ttsPlayBtn) return;
  const tts = state.health?.tts;
  const ready = Boolean(tts?.ready && Array.isArray(tts.voices) && tts.voices.length);
  if (!ready) {
    els.ttsControls.hidden = true;
    return;
  }
  els.ttsControls.hidden = false;
  const job = state.selected;
  const index = Number.isInteger(state.activePage) ? state.activePage : 0;
  const page = job?.pages?.[index];
  const hasText = Boolean(
    page && page.status === "done" && getPageValue(job, index).trim(),
  );
  const busy = state.ttsStatus !== "idle";
  const voice = state.ttsVoice || els.ttsVoice.value || tts.default_voice || "voice";
  els.ttsPlayBtn.disabled = busy ? false : !hasText;
  let label = "Read page";
  let title = hasText
    ? `Read page ${page.page} aloud with ${voice}`
    : "Finish this page with text before reading it aloud";
  let aria = label;
  if (state.ttsStatus === "loading") {
    label = "Cancel";
    title = "Cancel preparing speech";
    aria = "Cancel preparing speech";
  } else if (state.ttsStatus === "playing") {
    label = "Stop";
    title = "Stop reading aloud";
    aria = "Stop reading aloud";
  } else if (hasText) {
    aria = `Read page ${page.page} aloud`;
  }
  els.ttsPlayLabel.textContent = label;
  els.ttsPlayBtn.title = title;
  els.ttsPlayBtn.setAttribute("aria-label", aria);
  const active = state.ttsStatus !== "idle";
  els.ttsPlayIcon.hidden = active;
  els.ttsStopIcon.hidden = !active;
  els.ttsPlayBtn.classList.toggle("is-playing", active);
}

function finishTTSPlayback() {
  const audio = state.ttsAudio;
  const url = state.ttsUrl;
  state.ttsAudio = null;
  state.ttsUrl = null;
  state.ttsAbort = null;
  state.ttsStatus = "idle";
  state.ttsJobId = null;
  state.ttsPageIndex = null;
  if (audio) {
    audio.pause();
    audio.removeAttribute("src");
    try {
      audio.load();
    } catch (error) {
      /* ignore */
    }
  }
  if (url) URL.revokeObjectURL(url);
  updateTTSControls();
}

function stopTTS() {
  const controller = state.ttsAbort;
  state.ttsAbort = null;
  if (controller) {
    try {
      controller.abort();
    } catch (error) {
      /* ignore */
    }
  }
  finishTTSPlayback();
}

function onTTSVoiceChange() {
  state.ttsVoice = els.ttsVoice.value;
  saveTTSVoicePreference(state.ttsVoice);
  if (state.ttsStatus !== "idle") stopTTS();
  updateTTSControls();
}

function togglePageSpeech() {
  if (state.ttsStatus === "loading" || state.ttsStatus === "playing") {
    stopTTS();
    return;
  }
  readCurrentPageAloud();
}

async function readCurrentPageAloud() {
  const job = state.selected;
  if (!job) return;
  const index = Number.isInteger(state.activePage) ? state.activePage : 0;
  const page = job.pages[index];
  if (!page || page.status !== "done") {
    toast("Finish this page before reading it aloud.", "info");
    return;
  }
  const text = getPageValue(job, index).trim();
  if (!text) {
    toast(`Page ${page.page} has no text to read aloud yet.`, "info");
    return;
  }
  const voice = els.ttsVoice.value || state.ttsVoice || undefined;
  const controller = new AbortController();
  state.ttsStatus = "loading";
  state.ttsAbort = controller;
  state.ttsJobId = job.id;
  state.ttsPageIndex = index;
  updateTTSControls();

  try {
    const response = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice }),
      signal: controller.signal,
    });
    if (!response.ok) {
      let detail = "";
      try {
        const data = await response.json();
        if (typeof data?.detail === "string") detail = data.detail;
        else if (Array.isArray(data?.detail)) {
          detail = data.detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
        }
      } catch (parseError) {
        /* use status text */
      }
      throw new Error(detail || `Could not prepare speech (${response.status}).`);
    }
    const blob = await response.blob();
    if (!blob.size) throw new Error("The speech service returned empty audio.");
    if (controller.signal.aborted) return;
    state.ttsAbort = null;
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    state.ttsAudio = audio;
    state.ttsUrl = url;
    state.ttsStatus = "playing";
    audio.addEventListener("ended", () => {
      if (state.ttsAudio === audio) finishTTSPlayback();
    });
    audio.addEventListener("error", () => {
      if (state.ttsAudio === audio) {
        finishTTSPlayback();
        toast("Could not play the synthesized speech.", "error");
      }
    });
    updateTTSControls();
    try {
      await audio.play();
    } catch (playError) {
      if (state.ttsAudio === audio) {
        throw new Error(playError?.message || "The browser blocked audio playback.");
      }
    }
  } catch (error) {
    if (error && error.name === "AbortError") return;
    const stillCurrent =
      state.ttsJobId === job.id &&
      state.ttsPageIndex === index &&
      state.ttsStatus !== "idle";
    if (stillCurrent) finishTTSPlayback();
    if (stillCurrent) {
      toast(`Could not read page aloud: ${error.message}`, "error", 7000);
    }
  }
}

/* -------------------------------------------------------------- export text */
function stripForExport(text) {
  return String(text ?? "").replace(/\r\n?/g, "\n").trim();
}

function fenceFor(text) {
  const runs = text.match(/`+/g) || [];
  const longest = runs.reduce((max, run) => Math.max(max, run.length), 0);
  return "`".repeat(Math.max(3, longest + 1));
}

function pageExportText(page, value) {
  if (page.status === "done") return stripForExport(value);
  if (page.status === "error") return `Error: ${page.error || "OCR failed on this page."}`;
  if (page.status === "skipped") return "This page was not processed because the job was cancelled.";
  return "This page has not been processed yet.";
}

function buildMarkdown(job) {
  const lines = [
    `# OCR Results - ${job.filename}`,
    "",
    `Generated on: ${formatTimestamp(new Date())}`,
    "",
    `Total pages: ${job.page_count}`,
    "",
    "---",
    "",
  ];
  job.pages.forEach((page, index) => {
    const text = pageExportText(page, getPageValue(job, index));
    const fence = fenceFor(text);
    lines.push(`## Page ${page.page}`, "", `${fence}burmese`, text, fence, "", "---", "");
  });
  return `${lines.join("\n").replace(/\n+$/, "")}\n`;
}

function buildPlainText(job) {
  const parts = [];
  job.pages.forEach((page, index) => {
    if (page.status === "done") {
      const text = stripForExport(getPageValue(job, index));
      if (text) parts.push(text);
    } else if (page.status === "error") {
      parts.push(`[Page ${page.page}: ${page.error || "OCR failed on this page."}]`);
    }
  });
  return parts.join("\n\n");
}

function copyAllText() {
  const job = state.selected;
  if (!job) return;
  const text = buildPlainText(job);
  if (!text.trim()) {
    toast("There is no extracted text to copy yet.", "info");
    return;
  }
  copyText(text, "Extracted text copied.");
}

function safeStem(filename) {
  const stem = String(filename || "document").replace(/\.pdf$/i, "");
  const cleaned = stem.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").replace(/^[ .]+|[ .]+$/g, "").slice(0, 80);
  return cleaned || "document";
}

function downloadJob(format) {
  const job = state.selected;
  if (!job) return;
  const extension = format === "md" ? "md" : "txt";
  const content = extension === "md" ? buildMarkdown(job) : buildPlainText(job);
  if (!content.trim()) {
    toast("There is no extracted text to download yet.", "info");
    return;
  }

  const filename = `${safeStem(job.filename)}_extracted.${extension}`;
  const blob = new Blob([content], {
    type: extension === "md" ? "text/markdown;charset=utf-8" : "text/plain;charset=utf-8",
  });
  triggerBlobDownload(blob, filename);
  toast(`Downloaded ${filename}`, "success");
}

function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.style.display = "none";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

async function exportFormatted(format) {
  if (state.exportBusy) return;
  const job = state.selected;
  if (!job) return;
  const pages = [];
  job.pages.forEach((page, index) => {
    if (page.status !== "done") return;
    const text = stripForExport(getPageValue(job, index));
    if (text) pages.push({ page: Number(page.page) || index + 1, text });
  });
  if (!pages.length) {
    toast("Add some edited text on a finished page before exporting.", "info");
    return;
  }

  const isPdf = format === "pdf";
  const noun = isPdf ? "PDF" : "Word";
  const button = isPdf ? els.downloadPdfBtn : els.downloadDocxBtn;
  const idleHtml = button.innerHTML;
  state.exportBusy = true;
  els.downloadPdfBtn.disabled = true;
  els.downloadDocxBtn.disabled = true;
  button.classList.add("is-busy");
  button.setAttribute("aria-busy", "true");
  button.innerHTML = `<span class="spinner spinner--inline" aria-hidden="true"></span> Building ${noun}…`;

  try {
    let response;
    try {
      response = await fetch(`/api/export/${format}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: job.filename, pages }),
      });
    } catch (networkError) {
      throw new Error("Can't reach the local server. Is the app still running?");
    }
    if (!response.ok) {
      let detail = "";
      try {
        const data = await response.json();
        if (typeof data?.detail === "string") detail = data.detail;
        else if (Array.isArray(data?.detail)) {
          detail = data.detail.map((item) => item.msg || JSON.stringify(item)).join("; ");
        }
      } catch (parseError) {
        /* fall back to the status text */
      }
      throw new Error(detail || `The server could not build the ${noun} export (${response.status}).`);
    }
    const blob = await response.blob();
    if (!blob.size) throw new Error(`The server returned an empty ${noun} file.`);
    const filename = `${safeStem(job.filename)}_edited.${format}`;
    triggerBlobDownload(blob, filename);
    toast(`Downloaded ${filename} — ${pages.length} page${pages.length === 1 ? "" : "s"} formatted.`, "success");
  } catch (error) {
    toast(`Could not export ${noun}: ${error.message}`, "error", 7000);
  } finally {
    state.exportBusy = false;
    button.innerHTML = idleHtml;
    button.classList.remove("is-busy");
    button.removeAttribute("aria-busy");
    if (state.selected) updateExportControls(state.selected);
    else {
      button.disabled = true;
      els.downloadPdfBtn.disabled = true;
      els.downloadDocxBtn.disabled = true;
    }
  }
}

/* ------------------------------------------------------------- clipboard */
async function copyText(text, successMessage) {
  if (!text) {
    toast("There is nothing to copy yet.", "info");
    return false;
  }
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      fallbackCopy(text);
    }
    toast(successMessage, "success");
    return true;
  } catch (error) {
    try {
      fallbackCopy(text);
      toast(successMessage, "success");
      return true;
    } catch (fallbackError) {
      toast("Copy failed. Select the text and copy it manually.", "error");
      return false;
    }
  }
}

function fallbackCopy(text) {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "0";
  textarea.style.left = "-9999px";
  document.body.appendChild(textarea);
  textarea.focus();
  textarea.select();
  const ok = document.execCommand("copy");
  textarea.remove();
  if (!ok) throw new Error("Copy command was rejected.");
}

/* ------------------------------------------------------------------ toasts */
function toast(message, type = "info", duration = 4200) {
  const iconName = type === "success" ? "check" : type === "error" ? "alert" : "info";
  const item = h(
    "div",
    { class: `toast toast--${type}`, role: type === "error" ? "alert" : "status" },
    icon(iconName),
    h("span", { text: String(message) }),
  );
  els.toastRegion.appendChild(item);
  while (els.toastRegion.children.length > 4) els.toastRegion.firstElementChild.remove();
  window.setTimeout(() => {
    item.classList.add("is-leaving");
    window.setTimeout(() => item.remove(), 220);
  }, duration);
}

/* ------------------------------------------------------------------ modals */
function getOpenModal() {
  return [
    els.markdownModal,
    els.setupModal,
    els.confirmModal,
    els.aiSettingsModal,
    els.aiRefineModal,
  ].find((modal) => modal && !modal.hidden) || null;
}

function openModal(modal, trigger) {
  if (!modal) return;
  const other = getOpenModal();
  if (other && other !== modal) closeModal(other, false);
  state.modalTrigger = trigger || document.activeElement;
  modal.hidden = false;
  document.body.classList.add("modal-open");
  const dialog = modal.querySelector(".modal__dialog");
  if (dialog) window.setTimeout(() => dialog.focus({ preventScroll: true }), 0);
}

function closeModal(modal, restoreFocus = true) {
  if (!modal || modal.hidden) return;
  if (modal === els.aiRefineModal && state.aiRefining) {
    stopAIRefine();
    return;
  }
  modal.hidden = true;
  if (modal === els.confirmModal && !state.deleteBusy) state.pendingDeleteId = null;
  if (!getOpenModal()) document.body.classList.remove("modal-open");
  const trigger = state.modalTrigger;
  state.modalTrigger = null;
  if (restoreFocus && trigger && typeof trigger.focus === "function" && trigger.isConnected) {
    trigger.focus({ preventScroll: true });
  }
}

function openMarkdownModal(trigger) {
  const job = state.selected;
  if (!job || !hasExportableText(job)) {
    toast("Extracted text will be available to preview once a page finishes.", "info");
    return;
  }
  els.markdownPreview.textContent = buildMarkdown(job);
  openModal(els.markdownModal, trigger || els.markdownBtn);
}

function onDocumentKeydown(event) {
  const open = getOpenModal();
  if (!open) {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    const target = event.target;
    if (
      target &&
      typeof target.closest === "function" &&
      target.closest("input, textarea, select, [contenteditable='true'], .modal")
    ) {
      return;
    }
    if (stepPage(event.key === "ArrowRight" ? 1 : -1)) event.preventDefault();
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    closeModal(open);
    return;
  }
  if (event.key !== "Tab") return;

  const dialog = open.querySelector(".modal__dialog");
  const focusables = Array.from(
    open.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.offsetParent !== null);

  if (!focusables.length) {
    event.preventDefault();
    if (dialog) dialog.focus();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;

  if (event.shiftKey) {
    if (active === first || active === dialog || !open.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last) {
    event.preventDefault();
    first.focus();
  }
}

/* ------------------------------------------------------------------ uploads */
async function handleFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (!state.health) {
    toast("Still checking the OCR engine — try again in a moment.", "info");
    return;
  }
  if (!state.health.ready) {
    openSetupModal(els.setupButton);
    toast("Set up the OCR engine before adding PDFs.", "info");
    return;
  }

  const pdfFiles = [];
  for (const file of files) {
    const name = file.name || "document.pdf";
    const looksLikePdf = /\.pdf$/i.test(name) || file.type === "application/pdf";
    if (!looksLikePdf) {
      toast(`${name} was skipped — only PDF files are supported.`, "error");
      continue;
    }
    pdfFiles.push(file);
  }
  if (!pdfFiles.length) return;

  let firstCreatedId = null;
  for (const file of pdfFiles) {
    const pending = {
      key: `upload-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      name: file.name,
      size: file.size,
    };
    state.pendingUploads.push(pending);
    renderQueue();

    let created = null;
    try {
      created = await uploadFile(file);
    } catch (error) {
      toast(`${file.name}: ${error.message}`, "error", 7000);
      if (error.status === 503) await loadHealth();
    } finally {
      state.pendingUploads = state.pendingUploads.filter((item) => item.key !== pending.key);
      renderQueue();
    }

    if (created) {
      upsertSummary(created);
      renderQueue();
      if (!firstCreatedId) {
        firstCreatedId = created.id;
        await selectJob(firstCreatedId, { fromQueue: window.innerWidth <= 940 });
      }
      toast(`Added ${created.filename} — reading locally now.`, "info");
    }
  }
}

function uploadFile(file) {
  const form = new FormData();
  form.append("file", file, file.name);
  form.append("engine", els.optEngine.value || "tesseract");
  form.append("languages", els.optLanguages.value);
  form.append("psm", els.optPsm.value);
  form.append("zoom", els.optZoom.value);
  form.append("cleanup", els.optCleanup.checked ? "true" : "false");
  return api("/api/jobs", { method: "POST", body: form });
}

/* ------------------------------------------------------------ format utils */
function formatNumber(value) {
  return new Intl.NumberFormat().format(Number(value) || 0);
}

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10 * 1024 ? 1 : 0)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(ms) {
  const total = Math.max(0, Number(ms) || 0) / 1000;
  const rounded = total < 10 ? Number(total.toFixed(1)) : Math.round(total);
  if (rounded < 60) return `${rounded}s`;
  const minutes = Math.floor(rounded / 60);
  const seconds = rounded % 60;
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

function formatTimestamp(date) {
  const pad = (part) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

init();



