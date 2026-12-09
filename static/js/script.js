/* BlueVault front-end logic. No frameworks, just plain JavaScript + Bootstrap. */
(() => {
  "use strict";

  // ------------------------------------------------------------------
  // Login page: show / hide password
  // ------------------------------------------------------------------
  const toggle = document.getElementById("togglePassword");
  if (toggle) {
    const input = document.getElementById("password");
    toggle.addEventListener("click", () => {
      const show = input.type === "password";
      input.type = show ? "text" : "password";
      toggle.setAttribute("aria-label", show ? "Hide password" : "Show password");
      toggle.querySelector("i").className = show ? "bi bi-eye-slash" : "bi bi-eye";
    });
  }

  const configEl = document.getElementById("app-config");
  if (!configEl) return; // Not the dashboard page

  // ------------------------------------------------------------------
  // Settings and state
  // ------------------------------------------------------------------
  const cfg = configEl.dataset;
  const MAX_BYTES = Number(cfg.maxMb) * 1024 * 1024;
  const MAX_FILES = Number(cfg.maxFiles);
  const QUOTA_BYTES = Number(cfg.quotaMb) * 1024 * 1024;
  const ALLOWED = new Set(cfg.allowed.split(","));
  const CSRF = document.querySelector('meta[name="csrf-token"]').content;

  const TITLES = { overview: "Dashboard", files: "My files", upload: "Upload" };
  const ICONS = {
    Image: "bi-file-earmark-image",
    PDF: "bi-file-earmark-pdf",
    Document: "bi-file-earmark-text",
    Spreadsheet: "bi-file-earmark-spreadsheet",
    Presentation: "bi-file-earmark-slides",
    Archive: "bi-file-earmark-zip",
    Data: "bi-file-earmark-code",
    Other: "bi-file-earmark",
  };

  let files = [];
  let selected = [];
  let query = "";
  let pendingDelete = null;
  let currentView = "overview";

  const $ = (selector) => document.querySelector(selector);

  // ------------------------------------------------------------------
  // Small helpers
  // ------------------------------------------------------------------
  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let value = bytes / 1024;
    let i = 0;
    while (value >= 1024 && i < units.length - 1) { value /= 1024; i++; }
    return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[i]}`;
  }

  function formatDate(iso) {
    return new Date(iso).toLocaleString(undefined, {
      day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
    });
  }

  function extensionOf(name) {
    const i = name.lastIndexOf(".");
    return i === -1 ? "" : name.slice(i + 1).toLowerCase();
  }

  function toast(message, kind = "primary") {
    const el = document.createElement("div");
    el.className = `toast align-items-center text-bg-${kind} border-0`;
    el.setAttribute("role", kind === "danger" ? "alert" : "status");
    el.innerHTML =
      `<div class="d-flex"><div class="toast-body">${escapeHtml(message)}</div>` +
      `<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button></div>`;
    $("#toastArea").appendChild(el);
    const instance = new bootstrap.Toast(el, { delay: kind === "danger" ? 6000 : 3500 });
    el.addEventListener("hidden.bs.toast", () => el.remove());
    instance.show();
  }

  async function api(url, options = {}) {
    let response;
    try {
      response = await fetch(url, {
        ...options,
        headers: { "X-CSRF-Token": CSRF, Accept: "application/json", ...(options.headers || {}) },
      });
    } catch (err) {
      throw new Error("Cannot reach the server. Check your connection.");
    }
    if (response.status === 401) { window.location.href = "/login"; throw new Error("Please sign in again."); }
    let data = {};
    try { data = await response.json(); } catch (err) { /* empty body */ }
    if (!response.ok) throw new Error(data.error || "Something went wrong. Please try again.");
    return data;
  }

  // ------------------------------------------------------------------
  // Navigation between Dashboard / My files / Upload
  // ------------------------------------------------------------------
  function showView(name) {
    if (!TITLES[name]) name = "overview";
    currentView = name;
    document.querySelectorAll("[data-view-panel]").forEach((p) => {
      p.classList.toggle("d-none", p.dataset.viewPanel !== name);
    });
    document.querySelectorAll(".side-link[data-view]").forEach((a) => {
      const active = a.dataset.view === name;
      a.classList.toggle("active", active);
      if (active) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    $("#pageTitle").textContent = TITLES[name];
    if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);

    const menu = document.getElementById("sidebar");
    const offcanvas = bootstrap.Offcanvas.getInstance(menu);
    if (offcanvas) offcanvas.hide();
    window.scrollTo({ top: 0 });
  }

  window.addEventListener("hashchange", () => showView(location.hash.slice(1)));
  document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => showView(b.dataset.go)));

  // ------------------------------------------------------------------
  // Rendering
  // ------------------------------------------------------------------
  function emptyRow(columns, icon, title, text) {
    return `<tr><td colspan="${columns}"><div class="empty-state"><i class="bi ${icon}"></i><strong>${title}</strong>${text}</div></td></tr>`;
  }

  function renderStats(stats) {
    const used = stats.total_bytes;
    const quota = stats.quota_bytes || QUOTA_BYTES;
    const percent = Math.min(100, quota ? (used / quota) * 100 : 0);

    $("#statFiles").textContent = stats.total_files;
    $("#statUsed").textContent = formatBytes(used);
    $("#statFree").textContent = formatBytes(Math.max(0, quota - used));
    $("#statTypes").textContent = new Set(files.map((f) => f.type)).size;

    $("#quotaUsedText").textContent = `${formatBytes(used)} used`;
    $("#quotaTotalText").textContent = `of ${formatBytes(quota)}`;
    $("#quotaBar").style.width = `${percent}%`;
    $("#quotaBar").classList.toggle("warn", percent >= 90);
    $("#quotaBarWrap").setAttribute("aria-valuenow", Math.round(percent));

    const counts = {};
    files.forEach((f) => { counts[f.type] = (counts[f.type] || 0) + 1; });
    const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
    $("#typeList").innerHTML = entries.length
      ? entries.map(([type, n]) => `<li><span>${escapeHtml(type)}</span><span class="count">${n}</span></li>`).join("")
      : '<li class="text-muted">No files yet</li>';
  }

  function renderRecent() {
    const recent = files.slice(0, 5);
    $("#recentBody").innerHTML = recent.length
      ? recent.map((f) => `
        <tr>
          <td><div class="file-cell"><span class="file-icon"><i class="bi ${ICONS[f.type] || ICONS.Other}"></i></span>
            <span class="file-name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span></div></td>
          <td>${formatBytes(f.size)}</td>
          <td class="d-none d-md-table-cell">${formatDate(f.last_modified)}</td>
        </tr>`).join("")
      : emptyRow(3, "bi-inbox", "No files yet", "Upload your first file to see it here.");
  }

  function renderFiles() {
    const q = query.trim().toLowerCase();
    const shown = q ? files.filter((f) => f.name.toLowerCase().includes(q)) : files;

    $("#fileCount").textContent = q
      ? `${shown.length} of ${files.length} files match "${query.trim()}"`
      : `${files.length} ${files.length === 1 ? "file" : "files"}`;

    if (!shown.length) {
      $("#filesBody").innerHTML = q
        ? emptyRow(5, "bi-search", "No matching files", "Try a different name.")
        : emptyRow(5, "bi-cloud-arrow-up", "Your storage is empty", "Use the Upload button to add your first file.");
      return;
    }

    $("#filesBody").innerHTML = shown.map((f) => {
      const name = escapeHtml(f.name);
      return `
        <tr>
          <td><div class="file-cell"><span class="file-icon"><i class="bi ${ICONS[f.type] || ICONS.Other}"></i></span>
            <span class="file-name" title="${name}">${name}</span></div></td>
          <td class="d-none d-md-table-cell"><span class="type-badge">${escapeHtml(f.type)}</span></td>
          <td>${formatBytes(f.size)}</td>
          <td class="d-none d-lg-table-cell">${formatDate(f.last_modified)}</td>
          <td class="text-end"><div class="d-inline-flex gap-1">
            ${f.viewable ? `<button class="action-btn" data-action="view" data-name="${name}" aria-label="View ${name}" title="View"><i class="bi bi-eye"></i></button>` : ""}
            <button class="action-btn" data-action="download" data-name="${name}" aria-label="Download ${name}" title="Download"><i class="bi bi-download"></i></button>
            <button class="action-btn delete" data-action="delete" data-name="${name}" aria-label="Delete ${name}" title="Delete"><i class="bi bi-trash3"></i></button>
          </div></td>
        </tr>`;
    }).join("");
  }

  async function loadFiles() {
    try {
      const data = await api("/api/files");
      files = data.files;
      renderStats(data.stats);
      renderRecent();
      renderFiles();
    } catch (err) {
      toast(err.message, "danger");
      const message = emptyRow(5, "bi-cloud-slash", "Could not load your files", escapeHtml(err.message));
      $("#filesBody").innerHTML = message;
      $("#recentBody").innerHTML = emptyRow(3, "bi-cloud-slash", "Could not load your files", escapeHtml(err.message));
    }
  }

  // ------------------------------------------------------------------
  // Search
  // ------------------------------------------------------------------
  $("#searchInput").addEventListener("input", (e) => {
    query = e.target.value;
    if (query.trim() && currentView !== "files") showView("files");
    renderFiles();
  });

  $("#refreshButton").addEventListener("click", async () => {
    await loadFiles();
    toast("File list updated.", "primary");
  });

  // ------------------------------------------------------------------
  // View, download, delete
  // ------------------------------------------------------------------
  $("#filesBody").addEventListener("click", async (e) => {
    const button = e.target.closest("button[data-action]");
    if (!button) return;
    const { action, name } = button.dataset;

    if (action === "delete") {
      pendingDelete = name;
      $("#deleteName").textContent = name;
      bootstrap.Modal.getOrCreateInstance($("#deleteModal")).show();
      return;
    }

    button.disabled = true;
    // Open the tab right away so the browser does not block it as a pop-up.
    const tab = action === "view" ? window.open("about:blank", "_blank") : null;
    if (tab) tab.opener = null;
    try {
      const data = await api(`/api/files/${encodeURIComponent(name)}/url?mode=${action}`);
      if (action === "view") {
        if (tab) tab.location.href = data.url; else window.location.href = data.url;
      } else {
        window.location.assign(data.url);
        toast(`Downloading ${name}`, "primary");
      }
    } catch (err) {
      if (tab) tab.close();
      toast(err.message, "danger");
    } finally {
      button.disabled = false;
    }
  });

  $("#confirmDelete").addEventListener("click", async () => {
    if (!pendingDelete) return;
    const name = pendingDelete;
    const button = $("#confirmDelete");
    button.disabled = true;
    try {
      await api(`/api/files/${encodeURIComponent(name)}`, { method: "DELETE" });
      toast(`Deleted ${name}`, "success");
      await loadFiles();
    } catch (err) {
      toast(err.message, "danger");
    } finally {
      button.disabled = false;
      pendingDelete = null;
      bootstrap.Modal.getOrCreateInstance($("#deleteModal")).hide();
    }
  });

  // ------------------------------------------------------------------
  // Upload
  // ------------------------------------------------------------------
  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");

  function addFiles(list) {
    for (const file of list) {
      const ext = extensionOf(file.name);
      let problem = "";
      if (selected.length >= MAX_FILES) problem = `You can upload up to ${MAX_FILES} files at a time.`;
      else if (!ext || !ALLOWED.has(ext)) problem = `${file.name}: .${ext || "?"} files are not allowed.`;
      else if (file.size === 0) problem = `${file.name}: the file is empty.`;
      else if (file.size > MAX_BYTES) problem = `${file.name}: larger than ${cfg.maxMb} MB.`;
      else if (selected.some((s) => s.name === file.name && s.size === file.size)) continue;

      if (problem) { toast(problem, "danger"); continue; }
      selected.push(file);
    }
    renderSelected();
  }

  function renderSelected() {
    $("#selectedList").innerHTML = selected.map((f, i) => `
      <li><i class="bi bi-file-earmark text-primary"></i>
        <span class="name" title="${escapeHtml(f.name)}">${escapeHtml(f.name)}</span>
        <span class="size">${formatBytes(f.size)}</span>
        <button type="button" class="btn-close" data-remove="${i}" aria-label="Remove ${escapeHtml(f.name)}"></button>
      </li>`).join("");
    $("#uploadButton").disabled = selected.length === 0;
    $("#clearSelection").disabled = selected.length === 0;
  }

  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
  });
  fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
  ["dragenter", "dragover"].forEach((t) => dropzone.addEventListener(t, (e) => {
    e.preventDefault(); dropzone.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach((t) => dropzone.addEventListener(t, (e) => {
    e.preventDefault(); dropzone.classList.remove("dragover");
  }));
  dropzone.addEventListener("drop", (e) => addFiles(e.dataTransfer.files));

  $("#selectedList").addEventListener("click", (e) => {
    const button = e.target.closest("[data-remove]");
    if (!button) return;
    selected.splice(Number(button.dataset.remove), 1);
    renderSelected();
  });
  $("#clearSelection").addEventListener("click", () => { selected = []; renderSelected(); });

  $("#uploadButton").addEventListener("click", () => {
    if (!selected.length) return;
    const form = new FormData();
    selected.forEach((f) => form.append("files", f));

    const wrap = $("#uploadProgressWrap");
    const bar = $("#uploadProgress");
    const button = $("#uploadButton");
    wrap.classList.remove("d-none");
    bar.style.width = "0%";
    bar.textContent = "0%";
    button.disabled = true;

    const finish = () => { button.disabled = selected.length === 0; wrap.classList.add("d-none"); };

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/upload");
    xhr.setRequestHeader("X-CSRF-Token", CSRF);
    xhr.setRequestHeader("Accept", "application/json");

    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const pct = Math.round((e.loaded / e.total) * 100);
      bar.style.width = `${pct}%`;
      bar.textContent = pct < 100 ? `${pct}%` : "Saving to S3...";
    };

    xhr.onerror = () => { finish(); toast("Upload failed. Cannot reach the server.", "danger"); };

    xhr.onload = async () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch (err) { /* not JSON */ }
      if (xhr.status === 401) { window.location.href = "/login"; return; }

      finish();
      (data.uploaded || []).forEach((name) => toast(`Uploaded ${name}`, "success"));
      (data.errors || []).forEach((item) => toast(`${item.name}: ${item.error}`, "danger"));
      if (data.error) toast(data.error, "danger");

      if (data.uploaded && data.uploaded.length) {
        selected = [];
        renderSelected();
        await loadFiles();
        showView("files");
      } else if (!data.error && !(data.errors || []).length) {
        toast("Upload failed. Please try again.", "danger");
      }
    };

    xhr.send(form);
  });

  // ------------------------------------------------------------------
  // Start
  // ------------------------------------------------------------------
  showView(location.hash.slice(1));
  renderSelected();
  loadFiles();
})();
