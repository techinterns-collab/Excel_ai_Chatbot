const state = {
  user: null,
  files: [],
  workbookFilter: "",
  activeFileId: null,
  chatHistory: [],
  activePreview: null,
  activeSheetIndex: 0,
  previewFilter: "",
  previewLoading: false,
  previewError: false,
  previewRequestId: 0,
  activeView: "chat",
  chatBusy: false,
  uploadInProgress: false,
  chatProvider: "offline",
  chartInstance: null,         // current Chart.js instance in Charts view
  chartSuggestionRequestId: 0,
  inlineChartInstances: [],    // Chart.js instances inside chat messages
  chartSuggestions: [],        // suggestions for active file
};

const els = {
  toast: document.getElementById("toast"),
  authView: document.getElementById("auth-view"),
  appView: document.getElementById("app-view"),
  tabLogin: document.getElementById("tab-login"),
  tabRegister: document.getElementById("tab-register"),
  loginForm: document.getElementById("login-form"),
  registerForm: document.getElementById("register-form"),
  authError: document.getElementById("auth-error"),
  authSetupNotice: document.getElementById("auth-setup-notice"),
  authNotice: document.getElementById("auth-notice"),
  userBadge: document.getElementById("user-badge"),
  userAvatar: document.getElementById("user-avatar"),
  sidebar: document.getElementById("workspace-sidebar"),
  sidebarToggle: document.getElementById("sidebar-toggle"),
  mobileMenuToggle: document.getElementById("mobile-menu-toggle"),
  themeSelect: document.getElementById("theme-select"),
  topbarUploadBtn: document.getElementById("topbar-upload-btn"),
  composerUploadBtn: document.getElementById("composer-upload-btn"),
  logoutBtn: document.getElementById("logout-btn"),
  activeFileLabel: document.getElementById("active-file-label"),
  workbookSummaryPill: document.getElementById("workbook-summary-pill"),
  modeDot: document.getElementById("mode-dot"),
  modeBadge: document.getElementById("mode-badge"),
  dropzone: document.getElementById("dropzone"),
  fileInput: document.getElementById("excel-file-input"),
  maxSizeLabel: document.getElementById("max-size-label"),
  uploadStatus: document.getElementById("upload-status"),
  filesList: document.getElementById("files-list"),
  fileCount: document.getElementById("file-count"),
  workbookSearchWrap: document.getElementById("workbook-search-wrap"),
  workbookSearch: document.getElementById("workbook-search"),
  chatHistoryList: document.getElementById("chat-history-list"),
  historyCount: document.getElementById("history-count"),
  viewChatBtn: document.getElementById("view-chat-btn"),
  viewPreviewBtn: document.getElementById("view-preview-btn"),
  viewChartsBtn: document.getElementById("view-charts-btn"),
  chatView: document.getElementById("chat-view"),
  previewView: document.getElementById("preview-view"),
  chartsView: document.getElementById("charts-view"),
  sheetTabs: document.getElementById("sheet-tabs"),
  previewSearch: document.getElementById("preview-search"),
  sheetStats: document.getElementById("sheet-stats"),
  previewPrevBtn: document.getElementById("preview-prev-btn"),
  previewNextBtn: document.getElementById("preview-next-btn"),
  previewPageInfo: document.getElementById("preview-page-info"),
  previewBody: document.getElementById("preview-body"),
  chatMessages: document.getElementById("chat-messages"),
  chatForm: document.getElementById("chat-form"),
  chatInput: document.getElementById("chat-input"),
  composerContextHint: document.getElementById("composer-context-hint"),
  sendBtn: document.getElementById("send-btn"),
  clearChatBtn: document.getElementById("clear-chat-btn"),
  // Charts
  chartSheetSelect: document.getElementById("chart-sheet-select"),
  chartTypeSelect: document.getElementById("chart-type-select"),
  chartXSelect: document.getElementById("chart-x-select"),
  chartYSelect: document.getElementById("chart-y-select"),
  chartAggSelect: document.getElementById("chart-agg-select"),
  chartBuildBtn: document.getElementById("chart-build-btn"),
  chartExportBtn: document.getElementById("chart-export-btn"),
  chartSuggestionsRow: document.getElementById("chart-suggestions-row"),
  chartsEmpty: document.getElementById("charts-empty"),
  chartContainer: document.getElementById("chart-container"),
  chartResultSummary: document.getElementById("chart-result-summary"),
  chartDataDetails: document.getElementById("chart-data-details"),
  chartDataSummary: document.getElementById("chart-data-summary"),
  chartDataTable: document.getElementById("chart-data-table"),
  mainChartCanvas: document.getElementById("main-chart-canvas"),
};

function applyTheme(theme) {
  const allowedThemes = new Set(["dark", "light", "forest"]);
  const selectedTheme = allowedThemes.has(theme) ? theme : "dark";
  document.documentElement.dataset.theme = selectedTheme;
  els.themeSelect.value = selectedTheme;
  localStorage.setItem("excel-ai-theme", selectedTheme);
}

function setSidebarCollapsed(collapsed) {
  els.appView.classList.toggle("sidebar-collapsed", collapsed);
  els.sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
  els.sidebarToggle.setAttribute(
    "aria-label",
    collapsed ? "Expand sidebar" : "Collapse sidebar"
  );
  els.sidebarToggle.title = collapsed ? "Expand sidebar" : "Collapse sidebar";
  localStorage.setItem("excel-ai-sidebar-collapsed", String(collapsed));
}

function setMobileMenuOpen(open) {
  els.appView.classList.toggle("mobile-menu-open", open);
  els.mobileMenuToggle.setAttribute("aria-expanded", String(open));
  els.mobileMenuToggle.setAttribute(
    "aria-label",
    open ? "Close workbook menu" : "Open workbook menu"
  );
  if (
    !open &&
    els.sidebar.contains(document.activeElement) &&
    window.matchMedia("(max-width: 760px)").matches
  ) {
    els.mobileMenuToggle.focus();
  }
}

function syncChatControls() {
  els.chatInput.disabled = state.chatBusy || !state.activeFileId;
  els.sendBtn.disabled =
    state.chatBusy || !state.activeFileId || !els.chatInput.value.trim();
  els.clearChatBtn.disabled =
    !state.activeFileId || state.chatHistory.length === 0;
  els.composerContextHint.textContent = state.activeFileId
    ? "Questions use the selected workbook context"
    : "Upload a workbook to start asking questions";
}

applyTheme(localStorage.getItem("excel-ai-theme") || "dark");
setSidebarCollapsed(localStorage.getItem("excel-ai-sidebar-collapsed") === "true");
els.themeSelect.addEventListener("change", (event) => {
  applyTheme(event.target.value);
});
els.sidebarToggle.addEventListener("click", () => {
  setSidebarCollapsed(!els.appView.classList.contains("sidebar-collapsed"));
});
els.mobileMenuToggle.addEventListener("click", () => {
  setMobileMenuOpen(!els.appView.classList.contains("mobile-menu-open"));
});
document.addEventListener("click", (event) => {
  if (
    !els.appView.classList.contains("mobile-menu-open") ||
    !window.matchMedia("(max-width: 760px)").matches ||
    !(event.target instanceof Element) ||
    event.target.closest("#workspace-sidebar, #mobile-menu-toggle")
  ) {
    return;
  }
  setMobileMenuOpen(false);
});
els.topbarUploadBtn.addEventListener("click", () => els.fileInput.click());
els.composerUploadBtn.addEventListener("click", () => els.fileInput.click());
els.workbookSearch.addEventListener("input", () => {
  state.workbookFilter = els.workbookSearch.value;
  renderFilesList();
});

const SPARK_SVG = `
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
    <path d="M12 2L14.8 9.2L22 12L14.8 14.8L12 22L9.2 14.8L2 12L9.2 9.2L12 2Z" fill="url(#agMsgSpark)"/>
    <defs>
      <linearGradient id="agMsgSpark" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
        <stop stop-color="#818CF8"/>
        <stop offset="0.5" stop-color="#C084FC"/>
        <stop offset="1" stop-color="#22D3EE"/>
      </linearGradient>
    </defs>
  </svg>
`;

function showToast(message, type = "info") {
  els.toast.textContent = message;
  els.toast.className = `toast ${type}`;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    els.toast.classList.add("hidden");
  }, 3800);
}

function expireSession() {
  if (!state.user) return;

  state.user = null;
  state.files = [];
  state.chatHistory = [];
  clearActiveFileUI();
  renderFilesList();
  els.appView.classList.add("hidden");
  els.authView.classList.remove("hidden");
  showToast("Your session expired. Please sign in again.", "error");
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !url.startsWith("/api/auth/")) {
    expireSession();
    throw new Error("Your session expired. Please sign in again.");
  }
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatCellValue(val) {
  if (val === null || val === undefined || val === "") {
    return '<span class="empty-cell">EMPTY</span>';
  }
  if (typeof val === "number") {
    if (Number.isInteger(val)) return escapeHtml(val.toLocaleString());
    return escapeHtml(Number(val.toFixed(2)).toLocaleString());
  }
  return escapeHtml(val);
}

// ------------------------------------------------------------------
// View Switcher (Assistant / Data Preview / Charts)
// ------------------------------------------------------------------
function setView(viewName) {
  const selectedViewButton = {
    chat: els.viewChatBtn,
    preview: els.viewPreviewBtn,
    charts: els.viewChartsBtn,
  }[viewName];
  if (!selectedViewButton) return;
  state.activeView = viewName;
  [els.viewChatBtn, els.viewPreviewBtn, els.viewChartsBtn].forEach((button) => {
    const selected = button === selectedViewButton;
    button.setAttribute("aria-selected", String(selected));
    button.tabIndex = selected ? 0 : -1;
  });
  els.viewChatBtn.classList.toggle("active", viewName === "chat");
  els.viewPreviewBtn.classList.toggle("active", viewName === "preview");
  els.viewChartsBtn.classList.toggle("active", viewName === "charts");
  els.chatView.classList.toggle("hidden", viewName !== "chat");
  els.previewView.classList.toggle("hidden", viewName !== "preview");
  els.chartsView.classList.toggle("hidden", viewName !== "charts");
  if (viewName === "charts" && state.activeFileId) {
    loadChartSuggestions(els.chartSheetSelect.value).then(() => {
      if (!state.chartInstance && state.chartSuggestions.length > 0) {
        const first = state.chartSuggestions[0];
        if (els.chartSheetSelect) els.chartSheetSelect.value = first.sheet;
        if (els.chartTypeSelect) els.chartTypeSelect.value = first.type;
        updateChartColumnSelects({
          xCol: first.x_col,
          yCol: first.y_cols && first.y_cols[0] ? first.y_cols[0] : undefined,
        });
        if (first.agg && els.chartAggSelect) els.chartAggSelect.value = first.agg;
        buildChart();
      }
    });
  }
}

els.viewChatBtn.addEventListener("click", () => setView("chat"));
els.viewPreviewBtn.addEventListener("click", () => setView("preview"));
els.viewChartsBtn.addEventListener("click", () => setView("charts"));
[els.viewChatBtn, els.viewPreviewBtn, els.viewChartsBtn].forEach((button, index, buttons) => {
  button.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const nextIndex =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? buttons.length - 1
          : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) %
            buttons.length;
    buttons[nextIndex].focus();
    buttons[nextIndex].click();
  });
});
els.previewPrevBtn.addEventListener("click", () => {
  const sheet = state.activePreview?.sheets[state.activeSheetIndex];
  if (sheet && !state.previewLoading) {
    const pageSize = sheet.page_size || 50;
    loadPreviewPage(Math.max(0, (sheet.current_offset || 0) - pageSize));
  }
});
els.previewNextBtn.addEventListener("click", () => {
  const sheet = state.activePreview?.sheets[state.activeSheetIndex];
  if (sheet && !state.previewLoading && sheet.has_more) {
    const pageSize = sheet.page_size || 50;
    loadPreviewPage((sheet.current_offset || 0) + pageSize);
  }
});

// ------------------------------------------------------------------
// Auth Handling
// ------------------------------------------------------------------
els.tabLogin.addEventListener("click", () => {
  els.tabLogin.classList.add("active");
  els.tabRegister.classList.remove("active");
  els.tabLogin.setAttribute("aria-selected", "true");
  els.tabRegister.setAttribute("aria-selected", "false");
  els.tabLogin.tabIndex = 0;
  els.tabRegister.tabIndex = -1;
  els.loginForm.classList.remove("hidden");
  els.registerForm.classList.add("hidden");
  document.querySelector(".auth-card-kicker").textContent = "WELCOME TO YOUR WORKSPACE";
  document.querySelector(".auth-card h2").textContent = "Sign in to continue";
  els.authError.classList.add("hidden");
  els.authNotice.classList.add("hidden");
});

els.tabRegister.addEventListener("click", () => {
  els.tabRegister.classList.add("active");
  els.tabLogin.classList.remove("active");
  els.tabRegister.setAttribute("aria-selected", "true");
  els.tabLogin.setAttribute("aria-selected", "false");
  els.tabRegister.tabIndex = 0;
  els.tabLogin.tabIndex = -1;
  els.registerForm.classList.remove("hidden");
  els.loginForm.classList.add("hidden");
  document.querySelector(".auth-card-kicker").textContent = "A BETTER WAY TO EXPLORE DATA";
  document.querySelector(".auth-card h2").textContent = "Create your account";
  els.authError.classList.add("hidden");
  els.authNotice.classList.add("hidden");
});

[els.tabLogin, els.tabRegister].forEach((tab, index, tabs) => {
  tab.addEventListener("keydown", (event) => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const targetIndex =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? tabs.length - 1
          : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) %
            tabs.length;
    tabs[targetIndex].focus();
    tabs[targetIndex].click();
  });
});

document.querySelectorAll(".password-toggle").forEach((toggle) => {
  toggle.addEventListener("click", () => {
    const input = document.getElementById(toggle.dataset.target);
    if (!input) {
      throw new Error(`Password input '${toggle.dataset.target}' was not found.`);
    }
    const showPassword = input.type === "password";
    input.type = showPassword ? "text" : "password";
    toggle.textContent = showPassword ? "Hide" : "Show";
    toggle.setAttribute("aria-label", `${showPassword ? "Hide" : "Show"} password`);
    toggle.setAttribute("aria-pressed", String(showPassword));
  });
});

const registrationPassword = document.getElementById("reg-password");
const passwordGuidance = document.getElementById("password-guidance");
function updatePasswordGuidance() {
  const meetsMinimum = registrationPassword.value.length >= 8;
  passwordGuidance.textContent = meetsMinimum
    ? "Minimum length met."
    : "Use at least 8 characters.";
  passwordGuidance.classList.toggle("is-valid", meetsMinimum);
}
registrationPassword.addEventListener("input", updatePasswordGuidance);

function showAuthNotice(message) {
  els.authNotice.textContent = message;
  els.authNotice.classList.remove("hidden");
}

function showAuthError(message) {
  els.authNotice.classList.add("hidden");
  els.authError.textContent = message;
  els.authError.classList.remove("hidden");
}

els.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  els.authError.classList.add("hidden");
  els.authNotice.classList.add("hidden");
  const identifier = document.getElementById("login-identifier").value.trim();
  const password = document.getElementById("login-password").value;
  const submitButton = document.getElementById("login-submit-btn");
  const submitLabel = submitButton.querySelector(".auth-submit-label");
  submitButton.disabled = true;
  submitButton.classList.add("is-loading");
  submitLabel.textContent = "Signing in...";
  els.loginForm.setAttribute("aria-busy", "true");

  try {
    const data = await apiFetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identifier, password }),
    });
    state.user = data.user;
    await enterWorkspace();
  } catch (err) {
    showAuthError(err.message);
  } finally {
    submitButton.disabled = false;
    submitButton.classList.remove("is-loading");
    submitLabel.textContent = "Sign in to workspace";
    els.loginForm.removeAttribute("aria-busy");
  }
});

els.registerForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  els.authError.classList.add("hidden");
  els.authNotice.classList.add("hidden");
  const username = document.getElementById("reg-username").value.trim();
  const email = document.getElementById("reg-email").value.trim();
  const password = document.getElementById("reg-password").value;
  const submitButton = document.getElementById("register-submit-btn");
  const submitLabel = submitButton.querySelector(".auth-submit-label");
  submitButton.disabled = true;
  submitButton.classList.add("is-loading");
  submitLabel.textContent = "Creating account...";
  els.registerForm.setAttribute("aria-busy", "true");

  try {
    const data = await apiFetch("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, email, password }),
    });
    els.tabLogin.click();
    document.getElementById("login-identifier").value = email;
    showAuthNotice(data.message);
    document.getElementById("reg-password").value = "";
    updatePasswordGuidance();
  } catch (err) {
    showAuthError(err.message);
  } finally {
    submitButton.disabled = false;
    submitButton.classList.remove("is-loading");
    submitLabel.textContent = "Create your account";
    els.registerForm.removeAttribute("aria-busy");
  }
});

els.logoutBtn.addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  state.user = null;
  state.files = [];
  state.workbookFilter = "";
  els.workbookSearch.value = "";
  state.activeFileId = null;
  state.chatHistory = [];
  state.previewRequestId += 1;
  state.previewLoading = false;
  state.previewError = false;
  state.activePreview = null;
  els.previewView.removeAttribute("aria-busy");
  els.appView.classList.add("hidden");
  els.authView.classList.remove("hidden");
});

// ------------------------------------------------------------------
// Workspace Initialization
// ------------------------------------------------------------------
async function checkHealth() {
  try {
    const info = await apiFetch("/api/health");
    state.chatProvider = info.chat_provider || "offline";
    els.maxSizeLabel.textContent = info.max_file_size_mb || 16;
    if (state.chatProvider === "grok") {
      els.modeBadge.textContent = "Grok + FAISS";
      els.modeDot.className = "status-dot openai";
      els.modeBadge.title = "Grok generates answers using retrieved workbook context.";
    } else if (state.chatProvider === "openai") {
      els.modeBadge.textContent = "OpenAI Hybrid";
      els.modeDot.className = "status-dot openai";
    } else {
      els.modeBadge.textContent = "Pandas + Local FAISS";
      els.modeDot.className = "status-dot offline";
      els.modeBadge.title = "Configure GROK_API_KEY or OPENAI_API_KEY to enable AI-generated answers.";
    }
  } catch {
    els.modeBadge.textContent = "Offline";
  }
}

async function enterWorkspace() {
  els.authView.classList.add("hidden");
  els.appView.classList.remove("hidden");
  els.userBadge.textContent = state.user.username;
  els.userAvatar.textContent = state.user.username.slice(0, 1);
  setView("chat");
  await checkHealth();
  await loadUserFiles();
}

async function loadUserFiles() {
  try {
    const data = await apiFetch("/api/files");
    state.files = data.files || [];
    renderFilesList();

    if (state.files.length > 0) {
      const stillExists = state.files.some((f) => f.file_id === state.activeFileId);
      const targetId = stillExists ? state.activeFileId : state.files[0].file_id;
      await selectFile(targetId);
    } else {
      clearActiveFileUI();
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

function destroyInlineCharts() {
  state.inlineChartInstances.forEach((inst) => {
    try { inst.destroy(); } catch { /* ignore */ }
  });
  state.inlineChartInstances = [];
}

function clearActiveFileUI() {
  state.activeFileId = null;
  state.chatHistory = [];
  state.previewRequestId += 1;
  state.previewLoading = false;
  state.previewError = false;
  state.activePreview = null;
  state.chartSuggestions = [];
  if (state.chartInstance) { state.chartInstance.destroy(); state.chartInstance = null; }
  destroyInlineCharts();
  els.previewView.removeAttribute("aria-busy");
  els.activeFileLabel.textContent = "No workbook selected";
  els.workbookSummaryPill.classList.add("hidden");
  els.sheetTabs.innerHTML = "";
  els.sheetStats.textContent = "Upload or select a workbook";
  els.previewPageInfo.textContent = "No rows";
  els.previewPrevBtn.disabled = true;
  els.previewNextBtn.disabled = true;
  els.chartSuggestionsRow.innerHTML = "";
  els.chartsEmpty.classList.remove("hidden");
  els.chartContainer.classList.add("hidden");
  els.chartResultSummary.classList.add("hidden");
  els.chartDataDetails.classList.add("hidden");
  els.chartExportBtn.disabled = true;
  els.chartSheetSelect.innerHTML = "";
  els.chartXSelect.innerHTML = "";
  els.chartYSelect.innerHTML = "";
  setChartControlsEnabled(false);
  renderSidebarHistory();
  els.previewBody.innerHTML = '<div class="empty-state">Upload an Excel workbook (.xls or .xlsx) to inspect its sheets and rows.</div>';
  state.chatBusy = false;
  syncChatControls();
  els.chatInput.placeholder = "Upload or select a workbook to start...";
  renderChatWelcome();
}

function renderFilesList() {
  els.fileCount.textContent = state.files.length;
  if (state.files.length === 0) {
    state.workbookFilter = "";
    els.workbookSearch.value = "";
    els.workbookSearchWrap.classList.add("hidden");
    els.filesList.innerHTML = '<li class="empty-hint">No workbooks uploaded yet.</li>';
    return;
  }

  els.workbookSearchWrap.classList.remove("hidden");
  const query = state.workbookFilter.trim().toLowerCase();
  const visibleFiles = state.files.filter((file) =>
    file.filename.toLowerCase().includes(query)
  );
  els.filesList.innerHTML = "";
  if (visibleFiles.length === 0) {
    els.filesList.innerHTML = '<li class="empty-hint search-empty-hint">No workbooks match that name.</li>';
    return;
  }

  visibleFiles.forEach((file) => {
    const li = document.createElement("li");
    li.className = `file-item ${file.file_id === state.activeFileId ? "active" : ""}`;
    const selectButton = document.createElement("button");
    selectButton.type = "button";
    selectButton.className = "file-select-btn";
    selectButton.setAttribute(
      "aria-current",
      file.file_id === state.activeFileId ? "true" : "false"
    );
    selectButton.innerHTML = `
      <span class="file-type-icon" aria-hidden="true">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7">
          <path d="M6 3.75h8l4 4v12.5H6z"/>
          <path d="M14 3.75v4h4M8.5 11h7M8.5 14h7M8.5 17h7"/>
        </svg>
      </span>
      <span class="file-item-copy">
        <span class="file-item-name" title="${escapeHtml(file.filename)}">${escapeHtml(file.filename)}</span>
        <span class="file-item-meta">${escapeHtml(file.file_status)}</span>
      </span>
      <span class="file-active-mark" aria-hidden="true">${file.file_id === state.activeFileId ? "✓" : ""}</span>
    `;
    selectButton.addEventListener("click", () => selectFile(file.file_id));

    const deleteButton = document.createElement("button");
    deleteButton.className = "file-delete-btn";
    deleteButton.title = `Delete ${file.filename}`;
    deleteButton.setAttribute("aria-label", `Delete workbook ${file.filename}`);
    deleteButton.type = "button";
    deleteButton.textContent = "×";
    deleteButton.addEventListener("click", async () => {
      await deleteFile(file.file_id, file.filename);
    });
    li.append(selectButton, deleteButton);
    els.filesList.appendChild(li);
  });
}

function renderSidebarHistory() {
  const recentTurns = state.chatHistory.slice(-50).reverse();
  els.historyCount.textContent = state.chatHistory.length;
  els.chatHistoryList.innerHTML = "";
  if (recentTurns.length === 0) {
    els.chatHistoryList.innerHTML =
      '<li class="empty-hint">Questions for this workbook will appear here.</li>';
    return;
  }

  recentTurns.forEach((turn) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chat-history-item";
    button.textContent = turn.question;
    button.title = turn.question;
    button.addEventListener("click", () => {
      setView("chat");
      const target = document.getElementById(`chat-turn-${turn.chat_id}`);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "center" });
        target.classList.add("history-highlight");
        setTimeout(() => target.classList.remove("history-highlight"), 1400);
      }
    });
    item.appendChild(button);
    els.chatHistoryList.appendChild(item);
  });
}

async function selectFile(fileId) {
  setMobileMenuOpen(false);
  state.chatBusy = false;
  state.chartSuggestionRequestId += 1;
  state.previewRequestId += 1;
  state.previewLoading = false;
  state.previewError = false;
  els.previewView.removeAttribute("aria-busy");
  state.activeFileId = fileId;
  setChartControlsEnabled(false);
  state.chatHistory = [];
  state.chartSuggestions = [];
  state.activeSheetIndex = 0;
  state.previewFilter = "";
  els.previewSearch.value = "";
  if (state.chartInstance) { state.chartInstance.destroy(); state.chartInstance = null; }
  destroyInlineCharts();
  els.chartSheetSelect.innerHTML = "";
  els.chartSuggestionsRow.replaceChildren();
  els.chartsEmpty.classList.remove("hidden");
  els.chartContainer.classList.add("hidden");
  els.chartResultSummary.classList.add("hidden");
  els.chartDataDetails.classList.add("hidden");
  els.chartExportBtn.disabled = true;
  renderSidebarHistory();
  renderFilesList();

  const fileObj = state.files.find((f) => f.file_id === fileId);
  els.activeFileLabel.textContent = fileObj ? fileObj.filename : `File #${fileId}`;
  els.activeFileLabel.title = fileObj ? fileObj.filename : `File #${fileId}`;
  els.chatInput.value = "";
  syncChatControls();
  els.chatInput.placeholder = "Ask a focused question about this workbook...";

  try {
    const [previewRes, historyRes] = await Promise.all([
      apiFetch(`/api/files/${fileId}/preview`),
      apiFetch(`/api/chat/history/${fileId}`),
    ]);
    if (state.activeFileId !== fileId) return;
    state.activePreview = previewRes.preview;
    state.chatHistory = historyRes.history || [];
    els.workbookSummaryPill.textContent = `${state.activePreview.sheet_count} sheet(s) · ${state.activePreview.total_rows} rows`;
    els.workbookSummaryPill.classList.remove("hidden");
    renderPreview();
    renderChatHistory(state.chatHistory);
    renderSidebarHistory();
    syncChatControls();
    populateChartSelects(state.activePreview);
    if (state.activeView === "charts") setView("charts");
  } catch (err) {
    if (state.activeFileId === fileId) {
      showToast(err.message, "error");
    }
  }
}

async function deleteFile(fileId, filename) {
  if (!window.confirm(`Delete "${filename}"? This will remove the workbook and its conversation history.`)) {
    return;
  }
  try {
    await apiFetch(`/api/files/${fileId}`, { method: "DELETE" });
    showToast(`Deleted '${filename}'.`, "success");
    if (state.activeFileId === fileId) {
      state.activeFileId = null;
    }
    await loadUserFiles();
  } catch (err) {
    showToast(err.message, "error");
  }
}

// ------------------------------------------------------------------
// Upload Handling
// ------------------------------------------------------------------
els.fileInput.addEventListener("change", () => {
  if (els.fileInput.files.length > 0) {
    uploadFile(els.fileInput.files[0]);
    els.fileInput.value = "";
  }
});

els.dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  els.dropzone.classList.add("dragover");
});

els.dropzone.addEventListener("dragleave", () => {
  els.dropzone.classList.remove("dragover");
});

els.dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  els.dropzone.classList.remove("dragover");
  if (e.dataTransfer.files.length > 0) {
    uploadFile(e.dataTransfer.files[0]);
  }
});

async function uploadFile(file) {
  if (state.uploadInProgress) return;
  state.uploadInProgress = true;
  setMobileMenuOpen(false);
  const formData = new FormData();
  formData.append("file", file);

  els.uploadStatus.textContent = `Indexing "${file.name}"...`;
  els.uploadStatus.classList.remove("hidden");
  els.dropzone.setAttribute("aria-busy", "true");
  els.fileInput.disabled = true;
  els.topbarUploadBtn.disabled = true;
  els.composerUploadBtn.disabled = true;

  try {
    const data = await apiFetch("/api/upload", {
      method: "POST",
      body: formData,
    });
    showToast(data.message, "success");
    els.uploadStatus.textContent = `Uploaded "${file.name}".`;
    state.activeFileId = data.file.file_id;
    await loadUserFiles();
    setView("chat");
  } catch (err) {
    els.uploadStatus.textContent = `Upload failed: ${err.message}`;
    showToast(err.message, "error");
  } finally {
    state.uploadInProgress = false;
    els.dropzone.removeAttribute("aria-busy");
    els.fileInput.disabled = false;
    els.topbarUploadBtn.disabled = false;
    els.composerUploadBtn.disabled = false;
  }
}

// ------------------------------------------------------------------
// Excel Preview Rendering + Live Filter
// ------------------------------------------------------------------
els.previewSearch.addEventListener("input", (e) => {
  state.previewFilter = (e.target.value || "").toLowerCase().trim();
  renderPreview();
});

function renderPreview() {
  const preview = state.activePreview;
  if (!preview || !preview.sheets || preview.sheets.length === 0) {
    els.previewBody.innerHTML = '<div class="empty-state">No preview data available.</div>';
    return;
  }

  els.sheetTabs.innerHTML = "";
  preview.sheets.forEach((sheet, idx) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `sheet-tab ${idx === state.activeSheetIndex ? "active" : ""}`;
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", String(idx === state.activeSheetIndex));
    btn.tabIndex = idx === state.activeSheetIndex ? 0 : -1;
    btn.setAttribute("aria-controls", "preview-body");
    btn.textContent = `${sheet.sheet_name} (${sheet.row_count})`;
    btn.addEventListener("click", () => {
      state.previewRequestId += 1;
      state.previewLoading = false;
      state.previewError = false;
      els.previewView.removeAttribute("aria-busy");
      state.activeSheetIndex = idx;
      renderPreview();
    });
    btn.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      const tabs = Array.from(els.sheetTabs.querySelectorAll('[role="tab"]'));
      const targetIndex =
        event.key === "Home"
          ? 0
          : event.key === "End"
            ? tabs.length - 1
            : (idx + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) %
              tabs.length;
      state.activeSheetIndex = targetIndex;
      renderPreview();
      els.sheetTabs.querySelectorAll('[role="tab"]')[targetIndex]?.focus();
    });
    els.sheetTabs.appendChild(btn);
  });

  const activeSheet = preview.sheets[state.activeSheetIndex] || preview.sheets[0];
  const emptyTotal = Object.values(activeSheet.missing_counts || {}).reduce((a, b) => a + b, 0);
  els.sheetStats.textContent = `${activeSheet.row_count} rows · ${activeSheet.column_count} cols · ${emptyTotal} empty`;

  const cols = activeSheet.columns;
  let rows = activeSheet.current_rows || activeSheet.preview_rows || [];
  const pageSize = preview.page_size || activeSheet.page_size || 50;
  const offset = activeSheet.current_offset || 0;
  const pageEnd = Math.min(offset + rows.length, activeSheet.row_count);
  els.previewPageInfo.textContent = activeSheet.row_count
    ? `Rows ${offset + 1}–${pageEnd} of ${activeSheet.row_count}${state.previewError ? " · retry failed" : ""}`
    : "No rows";
  els.previewPrevBtn.disabled = state.previewLoading || offset === 0;
  els.previewNextBtn.disabled = state.previewLoading || !activeSheet.has_more;
  if (state.previewFilter) {
    rows = rows.filter((row) =>
      cols.some((c) => String(row[c] ?? "").toLowerCase().includes(state.previewFilter))
    );
  }

  if (rows.length === 0) {
    els.previewBody.innerHTML = '<div class="empty-state">No matching rows in preview.</div>';
    return;
  }

  let html = '<table class="data-table"><thead><tr><th class="row-num-cell">Row</th>';
  cols.forEach((col) => {
    html += `<th>${escapeHtml(col)}</th>`;
  });
  html += "</tr></thead><tbody>";

  rows.forEach((row) => {
    html += `<tr><td class="row-num-cell">${escapeHtml(row._excel_row)}</td>`;
    cols.forEach((col) => {
      html += `<td>${formatCellValue(row[col])}</td>`;
    });
    html += "</tr>";
  });

  html += "</tbody></table>";
  els.previewBody.innerHTML = html;
}

async function loadPreviewPage(offset) {
  const preview = state.activePreview;
  const fileId = state.activeFileId;
  const sheetIndex = state.activeSheetIndex;
  const sheet = preview?.sheets[sheetIndex];
  if (!preview || !sheet || state.previewLoading) return;

  const pageSize = sheet.page_size || 50;
  const requestedOffset = Math.max(
    0,
    Math.min(offset, Math.max(0, sheet.row_count - 1))
  );
  const requestId = ++state.previewRequestId;
  state.previewLoading = true;
  state.previewError = false;
  els.previewPageInfo.textContent = "Loading rows…";
  els.previewView.setAttribute("aria-busy", "true");
  els.previewPrevBtn.disabled = true;
  els.previewNextBtn.disabled = true;
  try {
    const data = await apiFetch(
      `/api/files/${fileId}/preview/sheets/${sheetIndex}/rows?offset=${requestedOffset}&limit=${pageSize}`
    );
    if (
      requestId !== state.previewRequestId ||
      fileId !== state.activeFileId ||
      preview !== state.activePreview
    ) {
      return;
    }
    if (
      !data.chunk ||
      data.chunk.offset !== requestedOffset ||
      !Array.isArray(data.chunk.rows) ||
      typeof data.chunk.has_more !== "boolean"
    ) {
      throw new Error("The server returned an invalid preview page. Please try again.");
    }
    sheet.current_rows = data.chunk.rows;
    sheet.current_offset = data.chunk.offset;
    sheet.has_more = data.chunk.has_more;
    sheet.row_count = data.chunk.total_rows;
    state.previewError = false;
  } catch (err) {
    if (requestId === state.previewRequestId) {
      state.previewError = true;
      showToast(err.message, "error");
    }
  } finally {
    if (requestId === state.previewRequestId) {
      state.previewLoading = false;
      els.previewView.removeAttribute("aria-busy");
      renderPreview();
    }
  }
}

// ------------------------------------------------------------------
// Chat Rendering & Submission
// ------------------------------------------------------------------
function bindPromptChips(container) {
  container.querySelectorAll(".prompt-chip, .prompt-card").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!state.activeFileId) {
        showToast("Upload or select a workbook first.", "error");
        return;
      }
      submitQuestion(btn.dataset.q);
    });
  });
  container.querySelectorAll(".welcome-upload-cta").forEach((button) => {
    button.addEventListener("click", () => els.fileInput.click());
  });
}

function renderChatWelcome() {
  const hasWorkbook = Boolean(state.activeFileId);
  const welcomeContent = hasWorkbook
    ? `
      <span class="welcome-eyebrow">WORKBOOK READY</span>
      <h2>What would you like to find?</h2>
      <p>Start with a suggestion or ask your own question. Answers stay connected to your workbook data.</p>
      <div class="welcome-prompt-grid">
        <button class="prompt-card" data-q="Summarize this Excel file.">
          <span class="prompt-card-number">01</span>
          <span><strong>Get an overview</strong><small>Sheets, columns, and key details</small></span>
          <span class="prompt-card-arrow" aria-hidden="true">↗</span>
        </button>
        <button class="prompt-card" data-q="Which columns contain empty values?">
          <span class="prompt-card-number">02</span>
          <span><strong>Check data quality</strong><small>Find blanks and missing values</small></span>
          <span class="prompt-card-arrow" aria-hidden="true">↗</span>
        </button>
        <button class="prompt-card" data-q="How many records are available?">
          <span class="prompt-card-number">03</span>
          <span><strong>Count your records</strong><small>Get a quick row count</small></span>
          <span class="prompt-card-arrow" aria-hidden="true">↗</span>
        </button>
      </div>
      <span class="welcome-input-hint">Or type a question in the box below</span>
    `
    : `
      <span class="welcome-eyebrow">READY WHEN YOU ARE</span>
      <h2>Your workbook analysis starts here</h2>
      <p>Upload an Excel workbook to ask questions, explore the rows, and turn the answers into charts.</p>
      <button class="welcome-upload-cta" type="button"><span aria-hidden="true">↑</span> Upload a workbook</button>
      <span class="welcome-file-hint">Excel .xlsx and .xls files</span>
    `;
  els.chatMessages.innerHTML = `
    <div class="chat-welcome ${hasWorkbook ? "has-workbook" : "needs-workbook"}">
      <div class="welcome-spark" aria-hidden="true">
        <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
          <path d="M12 2L14.8 9.2L22 12L14.8 14.8L12 22L9.2 14.8L2 12L9.2 9.2L12 2Z" fill="url(#agGradWelcome2)"/>
          <defs>
            <linearGradient id="agGradWelcome2" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
              <stop stop-color="#818CF8"/>
              <stop offset="0.5" stop-color="#C084FC"/>
              <stop offset="1" stop-color="#22D3EE"/>
            </linearGradient>
          </defs>
        </svg>
      </div>
      ${welcomeContent}
    </div>
  `;
  bindPromptChips(els.chatMessages);
}

function renderChatHistory(history) {
  destroyInlineCharts();
  if (!history || history.length === 0) {
    renderChatWelcome();
    return;
  }
  els.chatMessages.innerHTML = "";
  history.forEach((turn) => {
    appendUserMessage(turn.question, turn.chat_id);
    appendAssistantMessage({
      answer: turn.answer,
      sources: [],
      intent: turn.intent,
      supporting_data: turn.supporting_data,
    });
  });
  scrollChatToBottom();
}

function appendUserMessage(text, chatId = null) {
  const welcome = els.chatMessages.querySelector(".chat-welcome");
  if (welcome) welcome.remove();

  const div = document.createElement("div");
  div.className = "msg user";
  if (chatId !== null) {
    div.id = `chat-turn-${chatId}`;
  }
  div.innerHTML = `<div class="msg-bubble">${escapeHtml(text)}</div>`;
  els.chatMessages.appendChild(div);
}

function appendAssistantMessage(payload) {
  const div = document.createElement("div");
  div.className = "msg assistant";

  const row = document.createElement("div");
  row.className = "assistant-row";

  const avatar = document.createElement("div");
  avatar.className = "assistant-avatar";
  avatar.innerHTML = SPARK_SVG;

  const content = document.createElement("div");
  content.className = "assistant-content";

  const supportingRows = payload.supporting_data?.rows || [];
  const isSingleStructuredRecord =
    ["filtered_fields", "search_filter"].includes(payload.intent) &&
    supportingRows.length === 1;
  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  const intent = payload.intent || "general";
  const answer = String(payload.answer || "");
  const intentLabels = {
    filtered_fields: "MATCHED DATA",
    search_filter: "RECORD DETAILS",
    sum: "TOTAL",
    mean: "AVERAGE",
    max: "HIGHEST VALUE",
    min: "LOWEST VALUE",
    min_max: "HIGHEST & LOWEST",
    counting: "RECORD COUNT",
    entity_count: "ENTITY COUNT",
    comparison: "COMPARISON",
    groupby: "GROUPED BREAKDOWN",
    top_n: "TOP RANKING",
    chart: "CHART",
    missing_data: "DATA QUALITY",
    summary: "WORKBOOK SUMMARY",
    retrieval: "WORKBOOK RESULTS",
    no_match: "NO MATCH",
  };

  if (intentLabels[intent]) {
    const label = document.createElement("div");
    label.className = `answer-intent answer-intent-${intent}`;
    label.textContent = intentLabels[intent];
    content.appendChild(label);
  }

  if (
    ["summary", "comparison", "missing_data", "entity_count", "groupby", "top_n", "chart", "min_max"].includes(intent) &&
    answer.includes("\n")
  ) {
    bubble.classList.add("answer-lines");
    answer.split("\n").filter(Boolean).forEach((line) => {
      const item = document.createElement("p");
      item.textContent = line.replace(/^-\s*/, "");
      if (line.startsWith("- ")) item.className = "answer-line-item";
      bubble.appendChild(item);
    });
  } else {
    bubble.textContent = answer;
  }
  if (["sum", "mean", "max", "min", "counting"].includes(intent)) {
    bubble.classList.add("answer-highlight");
  }
  if (intent === "no_match") {
    bubble.classList.add("answer-no-match");
  }
  content.appendChild(bubble);

  if (!isSingleStructuredRecord && payload.sources && payload.sources.length > 0) {
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    payload.sources.slice(0, 4).forEach((src) => {
      const chip = document.createElement("span");
      chip.className = "source-chip";
      chip.textContent = src.row_number
        ? `${src.sheet_name} · Row ${src.row_number}`
        : `${src.sheet_name}`;
      meta.appendChild(chip);
    });
    content.appendChild(meta);
  }

  if (isSingleStructuredRecord) {
    const record = supportingRows[0];
    const columns = payload.supporting_data.columns || Object.keys(record);
    const fields = document.createElement("dl");
    fields.className = "result-field-grid";
    columns.forEach((column) => {
      if (["Sheet", "Row"].includes(column) || record[column] == null) return;
      const field = document.createElement("div");
      field.className = "result-field";
      const term = document.createElement("dt");
      term.textContent = column;
      const value = document.createElement("dd");
      value.textContent =
        typeof record[column] === "number"
          ? Number.isInteger(record[column])
            ? record[column].toLocaleString()
            : Number(record[column].toFixed(2)).toLocaleString()
          : String(record[column]);
      field.append(term, value);
      fields.appendChild(field);
    });
    if (fields.childElementCount > 0) content.appendChild(fields);
  }

  if (
    !isSingleStructuredRecord &&
    payload.supporting_data &&
    payload.supporting_data.rows &&
    payload.supporting_data.rows.length > 0
  ) {
    const details = document.createElement("details");
    details.className = "supporting-box";
    details.open =
      !payload.chart &&
      supportingRows.length > 1 &&
      ["filtered_fields", "search_filter", "comparison", "groupby", "top_n"].includes(intent);

    const cols = payload.supporting_data.columns || Object.keys(payload.supporting_data.rows[0]);
    let tableHtml = `<summary>View matching data (${payload.supporting_data.rows.length} row(s))</summary><div class="supporting-scroll"><table class="data-table"><thead><tr>`;
    cols.forEach((c) => {
      tableHtml += `<th>${escapeHtml(c)}</th>`;
    });
    tableHtml += "</tr></thead><tbody>";

    payload.supporting_data.rows.forEach((r) => {
      tableHtml += "<tr>";
      cols.forEach((c) => {
        tableHtml += `<td>${formatCellValue(r[c])}</td>`;
      });
      tableHtml += "</tr>";
    });
    tableHtml += "</tbody></table></div>";
    details.innerHTML = tableHtml;
    content.appendChild(details);
  }

  // Inline chart from response
  if (payload.chart && payload.chart.chartjs) {
    renderInlineChart(content, payload.chart.chartjs);
  }

  // Chart suggestions strip
  if (payload.chart_suggestions && payload.chart_suggestions.length > 0 && !payload.chart) {
    const sugBar = document.createElement("div");
    sugBar.className = "chat-chart-suggestions";
    const label = document.createElement("span");
    label.className = "suggest-label";
    label.textContent = "Visualise:";
    sugBar.appendChild(label);
    payload.chart_suggestions.slice(0, 3).forEach((s) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "suggestion-chip";
      btn.textContent = s.title;
      btn.title = s.description;
      btn.addEventListener("click", () => {
        setView("charts");
        if (els.chartSheetSelect) els.chartSheetSelect.value = s.sheet;
        if (els.chartTypeSelect) els.chartTypeSelect.value = s.type;
        updateChartColumnSelects({
          xCol: s.x_col,
          yCol: s.y_cols && s.y_cols[0] ? s.y_cols[0] : undefined,
        });
        if (s.agg && els.chartAggSelect) els.chartAggSelect.value = s.agg;
        buildChart();
      });
      sugBar.appendChild(btn);
    });
    content.appendChild(sugBar);
  }

  if (payload.query_suggestions && payload.query_suggestions.length > 0) {
    const queryBar = document.createElement("div");
    queryBar.className = "chat-chart-suggestions";
    const label = document.createElement("span");
    label.className = "suggest-label";
    label.textContent = "Try asking:";
    queryBar.appendChild(label);
    payload.query_suggestions.slice(0, 3).forEach((suggestion) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "suggestion-chip";
      button.textContent = suggestion;
      button.addEventListener("click", () => submitQuestion(suggestion));
      queryBar.appendChild(button);
    });
    content.appendChild(queryBar);
  }

  row.appendChild(avatar);
  row.appendChild(content);
  div.appendChild(row);
  els.chatMessages.appendChild(div);
}

function scrollChatToBottom() {
  els.chatMessages.scrollTop = els.chatMessages.scrollHeight;
}

async function submitQuestion(questionText) {
  const question = questionText.trim();
  if (!question) {
    showToast("Please enter a question.", "error");
    return;
  }
  if (!state.activeFileId) {
    showToast("Upload or select a workbook first.", "error");
    return;
  }
  if (state.chatBusy) return;

  const fileId = state.activeFileId;
  setView("chat");
  appendUserMessage(question);
  const userMessage = els.chatMessages.lastElementChild;
  els.chatInput.value = "";
  state.chatBusy = true;
  syncChatControls();

  const loadingEl = document.createElement("div");
  loadingEl.className = "msg assistant thinking";
  loadingEl.innerHTML = `
    <div class="assistant-row">
      <div class="assistant-avatar">${SPARK_SVG}</div>
      <div class="assistant-content"><div class="msg-bubble">Analyzing workbook...</div></div>
    </div>
  `;
  els.chatMessages.appendChild(loadingEl);
  scrollChatToBottom();

  try {
    const response = await apiFetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_id: fileId, question }),
    });
    if (state.activeFileId !== fileId) return;
    loadingEl.remove();
    if (response.chat_id) {
      userMessage.id = `chat-turn-${response.chat_id}`;
    }
    appendAssistantMessage(response);
    if (response.chat_id) {
      state.chatHistory.push({
        chat_id: response.chat_id,
        question,
        answer: response.answer,
        created_at: response.created_at,
      });
      renderSidebarHistory();
      syncChatControls();
    }
    scrollChatToBottom();
  } catch (err) {
    loadingEl.remove();
    if (state.activeFileId === fileId) {
      appendAssistantMessage({ answer: `Error: ${err.message}`, sources: [] });
      showToast(err.message, "error");
    }
  } finally {
    if (state.activeFileId === fileId) {
      state.chatBusy = false;
      syncChatControls();
      els.chatInput.focus();
    }
  }
}

els.chatForm.addEventListener("submit", (e) => {
  e.preventDefault();
  submitQuestion(els.chatInput.value);
});
els.chatInput.addEventListener("input", syncChatControls);

els.clearChatBtn.addEventListener("click", async () => {
  if (!state.activeFileId) return;
  if (!window.confirm("Clear all conversation history for this workbook?")) return;
  try {
    await apiFetch(`/api/chat/history/${state.activeFileId}`, { method: "DELETE" });
    state.chatHistory = [];
    destroyInlineCharts();
    renderChatWelcome();
    renderSidebarHistory();
    syncChatControls();
    showToast("Conversation cleared.", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

bindPromptChips(document);

// ------------------------------------------------------------------
// Charts View
// ------------------------------------------------------------------
function isIndexColName(colName) {
  return /^(sl\.?\s*no\.?|sr\.?\s*no\.?|s\.?\s*no\.?|no\.?|id|row\s*no|index|#)$/i.test(
    String(colName).trim()
  );
}

function isNumericDtype(dtype) {
  return /^(int|float|uint|number)/i.test(String(dtype || ""));
}

function applyChartThemeOptions(chartjsPayload) {
  const styles = getComputedStyle(document.documentElement);
  const textColor = styles.getPropertyValue("--text").trim() || "#f8fafc";
  const mutedColor = styles.getPropertyValue("--text-secondary").trim() || "#94a3b8";
  const gridColor = styles.getPropertyValue("--table-border").trim() || "rgba(255,255,255,0.08)";

  const clone = JSON.parse(JSON.stringify(chartjsPayload || {}));
  clone.options = clone.options || {};
  clone.options.responsive = true;
  clone.options.maintainAspectRatio = false;
  clone.options.plugins = clone.options.plugins || {};
  clone.options.plugins.legend = {
    ...(clone.options.plugins.legend || {}),
    labels: { color: textColor },
  };
  if (clone.options.plugins.title) {
    clone.options.plugins.title.color = textColor;
  }

  if (clone.type !== "pie" && clone.options.scales) {
    ["x", "y"].forEach((axis) => {
      if (!clone.options.scales[axis]) clone.options.scales[axis] = {};
      clone.options.scales[axis].ticks = {
        ...(clone.options.scales[axis].ticks || {}),
        color: mutedColor,
      };
      clone.options.scales[axis].grid = {
        ...(clone.options.scales[axis].grid || {}),
        color: gridColor,
      };
    });
  }
  return clone;
}

function populateChartSelects(preview) {
  if (!preview || !preview.sheets) return;
  const prevSheet = els.chartSheetSelect.value;
  els.chartSheetSelect.innerHTML = "";
  preview.sheets.forEach((sheet) => {
    const opt = document.createElement("option");
    opt.value = sheet.sheet_name;
    opt.textContent = sheet.sheet_name;
    if (sheet.sheet_name === prevSheet) opt.selected = true;
    els.chartSheetSelect.appendChild(opt);
  });
  updateChartColumnSelects();
  setChartControlsEnabled(true);
}

function setChartControlsEnabled(enabled) {
  [
    els.chartSheetSelect,
    els.chartTypeSelect,
    els.chartXSelect,
    els.chartYSelect,
    els.chartAggSelect,
    els.chartBuildBtn,
  ].forEach((control) => {
    control.disabled = !enabled;
  });
}

function syncChartControlsVisibility() {
  const chartType = els.chartTypeSelect.value;
  const isHistogram = chartType === "histogram";
  const isScatter = chartType === "scatter";
  els.chartYSelect.disabled = isHistogram;
  els.chartYSelect.classList.toggle("hidden", isHistogram);
  els.chartYSelect.closest(".chart-control")?.classList.toggle("hidden", isHistogram);
  els.chartAggSelect.disabled = isHistogram || isScatter;
  els.chartAggSelect.classList.toggle("hidden", isHistogram || isScatter);
  els.chartAggSelect.closest(".chart-control")?.classList.toggle(
    "hidden",
    isHistogram || isScatter
  );
}

function updateChartColumnSelects(preferred = {}) {
  const preview = state.activePreview;
  if (!preview) return;
  const sheetName = els.chartSheetSelect.value;
  const sheet = preview.sheets.find((s) => s.sheet_name === sheetName);
  if (!sheet) return;
  const cols = sheet.columns || [];
  const dtypes = sheet.dtypes || {};
  const chartType = els.chartTypeSelect ? els.chartTypeSelect.value : "bar";

  const metricNumCols = cols.filter((c) => isNumericDtype(dtypes[c]) && !isIndexColName(c));
  const anyNumCols = cols.filter((c) => isNumericDtype(dtypes[c]));
  const numCols = metricNumCols.length > 0 ? metricNumCols : anyNumCols;
  const catCols = cols.filter((c) => !isNumericDtype(dtypes[c]) && !isIndexColName(c));

  const xOptions = chartType === "histogram" || chartType === "scatter" ? (numCols.length ? numCols : cols) : cols;
  const yOptions = numCols.length ? numCols : cols;

  els.chartXSelect.innerHTML = "";
  xOptions.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c;
    opt.textContent = c;
    els.chartXSelect.appendChild(opt);
  });

  els.chartYSelect.innerHTML = "";
  yOptions.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c;
    opt.textContent = c;
    els.chartYSelect.appendChild(opt);
  });

  // Pick smart defaults so X and Y never collide on Sl. No.
  if (preferred.xCol && xOptions.includes(preferred.xCol)) {
    els.chartXSelect.value = preferred.xCol;
  } else if (chartType === "histogram" || chartType === "scatter") {
    els.chartXSelect.value = numCols[0] || cols[0] || "";
  } else {
    const monthCol = catCols.find((c) => /month|period|date/i.test(c));
    els.chartXSelect.value = monthCol || catCols[0] || cols[0] || "";
  }

  if (preferred.yCol && yOptions.includes(preferred.yCol)) {
    els.chartYSelect.value = preferred.yCol;
  } else if (chartType === "scatter") {
    const secondNum = numCols.find((c) => c !== els.chartXSelect.value);
    els.chartYSelect.value = secondNum || numCols[0] || "";
  } else {
    const nonXMetric = numCols.find((c) => c !== els.chartXSelect.value);
    els.chartYSelect.value = nonXMetric || yOptions[0] || "";
  }

  syncChartControlsVisibility();
}

els.chartSheetSelect.addEventListener("change", () => {
  updateChartColumnSelects();
  loadChartSuggestions(els.chartSheetSelect.value);
});

els.chartTypeSelect.addEventListener("change", () => {
  updateChartColumnSelects({
    xCol: els.chartXSelect.value,
    yCol: els.chartYSelect.value,
  });
});

els.chartExportBtn.addEventListener("click", () => {
  if (!state.chartInstance) return;
  const link = document.createElement("a");
  link.href = state.chartInstance.toBase64Image();
  link.download = "excel-ai-chart.png";
  link.click();
});

async function loadChartSuggestions(sheetName = null) {
  if (!state.activeFileId || !state.activePreview) return;
  if (els.chartSheetSelect.options.length === 0) {
    populateChartSelects(state.activePreview);
  }
  const fileId = state.activeFileId;
  const activeSheet = sheetName || els.chartSheetSelect.value;
  const requestId = ++state.chartSuggestionRequestId;
  const loadingMessage = document.createElement("span");
  loadingMessage.className = "chart-suggestions-loading";
  loadingMessage.textContent = "Finding chart ideas...";
  els.chartSuggestionsRow.replaceChildren(loadingMessage);
  try {
    const url = activeSheet
      ? `/api/files/${fileId}/charts/suggest?sheet=${encodeURIComponent(activeSheet)}`
      : `/api/files/${fileId}/charts/suggest`;
    const data = await apiFetch(url);
    if (
      state.activeFileId !== fileId ||
      requestId !== state.chartSuggestionRequestId
    ) {
      return;
    }
    state.chartSuggestions = data.suggestions || [];
    renderChartSuggestions(state.chartSuggestions);
  } catch (err) {
    if (
      state.activeFileId !== fileId ||
      requestId !== state.chartSuggestionRequestId
    ) {
      return;
    }
    state.chartSuggestions = [];
    els.chartSuggestionsRow.innerHTML = "";
    const message = document.createElement("span");
    message.className = "chart-suggestions-error";
    message.textContent = "Could not load chart suggestions.";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn btn-ghost btn-sm";
    retry.textContent = "Retry";
    retry.addEventListener("click", () => loadChartSuggestions(activeSheet));
    els.chartSuggestionsRow.append(message, retry);
    showToast(err.message, "error");
  }
}

function renderChartSuggestions(suggestions) {
  els.chartSuggestionsRow.innerHTML = "";
  if (!suggestions || suggestions.length === 0) {
    const emptyMessage = document.createElement("span");
    emptyMessage.className = "chart-suggestions-empty";
    emptyMessage.textContent = "No chart ideas for this sheet yet.";
    els.chartSuggestionsRow.appendChild(emptyMessage);
    return;
  }
  const label = document.createElement("span");
  label.className = "charts-suggestions-label";
  label.textContent = "Ideas for your data";
  els.chartSuggestionsRow.appendChild(label);
  suggestions.forEach((s) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "suggestion-chip";
    btn.textContent = s.title;
    btn.title = s.description;
    btn.addEventListener("click", () => {
      if (els.chartSheetSelect) els.chartSheetSelect.value = s.sheet;
      if (els.chartTypeSelect) els.chartTypeSelect.value = s.type;
      updateChartColumnSelects({
        xCol: s.x_col,
        yCol: s.y_cols && s.y_cols[0] ? s.y_cols[0] : undefined,
      });
      if (s.agg && els.chartAggSelect) els.chartAggSelect.value = s.agg;
      buildChart();
    });
    els.chartSuggestionsRow.appendChild(btn);
  });
}

async function buildChart() {
  if (!state.activeFileId) {
    showToast("Select a workbook first.", "error");
    return;
  }
  const chartType = els.chartTypeSelect.value;
  const payload = {
    chart_type: chartType,
    sheet: els.chartSheetSelect.value,
    x_col: els.chartXSelect.value,
    y_cols: chartType === "histogram" ? [] : [els.chartYSelect.value].filter(Boolean),
    agg: els.chartAggSelect.value,
  };
  if (!payload.sheet || !payload.x_col) {
    showToast("Select sheet and X axis.", "error");
    return;
  }
  if (chartType !== "histogram" && payload.y_cols.length === 0) {
    showToast("Select a Y axis column.", "error");
    return;
  }
  els.chartBuildBtn.disabled = true;
  els.chartBuildBtn.textContent = "Building…";
  try {
    const data = await apiFetch(`/api/files/${state.activeFileId}/charts/build`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    renderChart(data);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    els.chartBuildBtn.disabled = false;
    els.chartBuildBtn.textContent = "Build Chart";
  }
}

function renderChart(chartData) {
  if (typeof Chart === "undefined") {
    showToast("Chart.js failed to load. Please refresh the page.", "error");
    return;
  }
  els.chartsEmpty.classList.add("hidden");
  els.chartContainer.classList.remove("hidden");
  els.chartResultSummary.textContent = chartData.summary || chartData.title || "";
  els.chartResultSummary.classList.toggle("hidden", !els.chartResultSummary.textContent);

  if (state.chartInstance) {
    state.chartInstance.destroy();
    state.chartInstance = null;
  }
  // Replace canvas to fully reset Chart.js state
  const oldCanvas = els.mainChartCanvas;
  const newCanvas = document.createElement("canvas");
  newCanvas.id = "main-chart-canvas";
  newCanvas.setAttribute("role", "img");
  newCanvas.setAttribute("aria-label", chartData.title || "Chart visualization");
  oldCanvas.parentNode.replaceChild(newCanvas, oldCanvas);
  els.mainChartCanvas = newCanvas;

  const themed = applyChartThemeOptions(chartData.chartjs);
  state.chartInstance = new Chart(newCanvas.getContext("2d"), themed);
  els.chartExportBtn.disabled = false;

  const table = chartData.supporting_table;
  if (!table || !table.rows || table.rows.length === 0) {
    els.chartDataDetails.classList.add("hidden");
    els.chartDataTable.innerHTML = "";
    return;
  }
  const columns = table.columns || Object.keys(table.rows[0]);
  els.chartDataSummary.textContent = `View chart data (${table.rows.length} rows)`;
  let tableHtml = '<table class="data-table"><thead><tr>';
  columns.forEach((column) => {
    tableHtml += `<th>${escapeHtml(column)}</th>`;
  });
  tableHtml += "</tr></thead><tbody>";
  table.rows.forEach((row) => {
    tableHtml += "<tr>";
    columns.forEach((column) => {
      tableHtml += `<td>${formatCellValue(row[column])}</td>`;
    });
    tableHtml += "</tr>";
  });
  tableHtml += "</tbody></table>";
  els.chartDataTable.innerHTML = tableHtml;
  els.chartDataDetails.classList.remove("hidden");
}

// Render an inline mini-chart inside a chat message
function renderInlineChart(container, chartjsPayload) {
  if (typeof Chart === "undefined") {
    const note = document.createElement("div");
    note.className = "chart-error";
    note.textContent = "Chart library unavailable; unable to render visualization.";
    container.appendChild(note);
    return;
  }
  const wrap = document.createElement("div");
  wrap.className = "inline-chart-wrap";
  const canvas = document.createElement("canvas");
  wrap.appendChild(canvas);
  container.appendChild(wrap);
  try {
    const themed = applyChartThemeOptions(chartjsPayload);
    const inst = new Chart(canvas.getContext("2d"), themed);
    state.inlineChartInstances.push(inst);
  } catch (err) {
    wrap.remove();
    const note = document.createElement("div");
    note.className = "chart-error";
    note.textContent = `Chart rendering failed: ${err.message}`;
    container.appendChild(note);
  }
}

els.chartBuildBtn.addEventListener("click", buildChart);

// ------------------------------------------------------------------
// Boot
(async function init() {
  try {
    const data = await apiFetch("/api/auth/me");
    if (data.user) {
      state.user = data.user;
      await enterWorkspace();
    }
  } catch {
    // Keep the sign-in form visible when there is no active session.
  }
})();
