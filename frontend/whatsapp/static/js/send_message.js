/* esHtml / esRow (empty state): auto_mode.js-la irukku (adhu indha file-ku munnaadi load aagum) */
// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
let currentBatchId = null;
let currentExcelFileName = null;
let matchedRecords = [];      // from /api/excel/batch/<id>/matched
let selectedRecordIds = new Set();
let lastCheck = null;         // last "Upload" (filter) counts -> Verify & Send popup tiles

function escHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Plain text message; "\n" becomes a line break.
function showAlert(message, type) {
  const alertBox = document.getElementById("alert-box");
  if (!alertBox) return;
  alertBox.innerHTML = `<div class="alert alert-${type}">${escHtml(message).replace(/\n/g, "<br>")}</div>`;
  clearTimeout(showAlert._t);
  showAlert._t = setTimeout(() => { alertBox.innerHTML = ""; }, type === "error" ? 5000 : 4000);   // konja neram kazhichu thaanaa poidum
}

// Read a JSON response; if the server sent something else, explain it.
async function readJson(res) {
  const raw = await res.text();
  try {
    return JSON.parse(raw);
  } catch (_) {
    console.error("Non-JSON response:", res.status, raw);
    return { error: `Server error (HTTP ${res.status}). The app may have crashed - check the terminal window where app.py is running.` };
  }
}

function networkError(action, e) {
  return `Could not reach the app while ${action}. Is app.py still running? (${e.message})`;
}

// ---------------------------------------------------------------------------
// Problems panel: one row per Excel row that will not be sent, with the reason
// ---------------------------------------------------------------------------
let uploadSkippedRows = [];   // rows rejected while reading the Excel

function showIssues(title, issues, kind = "error") {
  const panel = document.getElementById("issue-panel");
  if (!panel) return;
  if (!issues || !issues.length) {
    panel.style.display = "none";
    return;
  }
  const sorted = [...issues].sort((a, b) => (a.row ?? 1e9) - (b.row ?? 1e9));
  document.getElementById("issue-title").textContent = `⚠ ${title} (${issues.length})`;
  document.getElementById("issue-body").innerHTML = sorted.map(i => `
    <tr>
      <td>${i.row ? escHtml(i.row) : "—"}</td>
      <td>${escHtml(i.name) || "—"}</td>
      <td style="white-space:nowrap;">${escHtml(formatPhone(i.phone)) || escHtml(i.phone) || "—"}</td>
      <td>${escHtml(i.file) || "—"}</td>
      <td class="issue-reason">${escHtml(i.reason)}</td>
    </tr>`).join("");
  panel.classList.toggle("warn", kind === "warn");
  panel.style.display = "block";
}

function hideIssues() {
  const panel = document.getElementById("issue-panel");
  if (panel) panel.style.display = "none";
}
document.getElementById("issue-close")?.addEventListener("click", hideIssues);

// ---------------------------------------------------------------------------
// Bulk Excel Upload
// ---------------------------------------------------------------------------
const excelInput = document.getElementById("excel-input");
const btnBulkExcel = document.getElementById("btn-bulk-excel");

if (btnBulkExcel && excelInput) {
  btnBulkExcel.addEventListener("click", () => excelInput.click());

  excelInput.addEventListener("change", async () => {
    const file = excelInput.files[0];
    if (!file) return;
    await uploadExcel(file);
    excelInput.value = "";
  });
}

async function uploadExcel(file) {
  const fd = new FormData();
  fd.append("file", file);
  showAlert("Uploading Excel file...", "success");

  try {
    const res = await fetch("/api/excel/upload", { method: "POST", body: fd });
    await handleExcelLoaded(res);
  } catch (e) {
    showAlert(networkError("uploading the Excel", e), "error");
  }
}

// Shared by "Bulk Excel" (file from PC) and "Success Download BP" (file from folder)
async function handleExcelLoaded(res) {
  hideIssues();
  uploadSkippedRows = [];
  lastCheck = null;
  const data = await readJson(res);
  if (!res.ok) {
    showAlert(data.error || "Could not read the Excel file.", "error");
    showIssues("Rows in the Excel with problems", data.skipped_rows || []);
    return false;
  }
  currentBatchId = data.batch_id;
  currentExcelFileName = data.file_name;
  uploadSkippedRows = data.skipped_rows || [];
  document.getElementById("count-strip").style.display = "none";
  document.getElementById("to-display").value = `${data.file_name} — ${data.total_records} recipient(s)`;
  renderExcelChip(data.file_name, data.total_records);
  if (uploadSkippedRows.length) {
    showAlert(
      `Excel uploaded — ${data.total_records} rows loaded, ${uploadSkippedRows.length} row(s) skipped because of problems (see the list below). Fix them in the Excel and upload again, or click 'Verify & Send' to continue with the valid rows.`,
      "error"
    );
    showIssues("Rows skipped from the Excel", uploadSkippedRows);
  } else {
    showAlert(`Excel uploaded successfully — ${data.total_records} records found. Click 'Verify & Send' to check and send.`, "success");
  }
  document.getElementById("btn-show").disabled = false;
  loadBoardingPassCounts();
  return true;
}

// ---------------------------------------------------------------------------
// "Success Download BP" folder picker
// ---------------------------------------------------------------------------
let folderPath = "";
let folderData = null;

async function openFolderPicker() {
  document.getElementById("folder-modal").classList.add("open");
  document.getElementById("folder-search").value = "";
  await loadFolder(folderPath);
}

function closeFolderPicker() {
  document.getElementById("folder-modal").classList.remove("open");
}

async function loadFolder(path) {
  const body = document.getElementById("folder-list-body");
  body.innerHTML = '<tr class="empty-row"><td colspan="4">Loading...</td></tr>';
  try {
    const res = await fetch("/api/excel/folder-files?path=" + encodeURIComponent(path || ""));
    const data = await readJson(res);
    if (!res.ok) {
      folderData = null;
      body.innerHTML = `<tr class="empty-row"><td colspan="4" style="color:var(--c-be123c, #be123c);">⚠ ${escHtml(data.error || "Could not open the folder.")}</td></tr>`;
      return;
    }
    folderData = data;
    folderPath = data.path || "";
    document.getElementById("folder-path").textContent =
      data.root + (folderPath ? "\\" + folderPath.replace(/\//g, "\\") : "");
    document.getElementById("folder-up").style.display = folderPath ? "" : "none";
    renderFolder();
  } catch (e) {
    body.innerHTML = `<tr class="empty-row"><td colspan="4" style="color:var(--c-be123c, #be123c);">⚠ ${escHtml(networkError("opening the folder", e))}</td></tr>`;
  }
}

function renderFolder() {
  const body = document.getElementById("folder-list-body");
  if (!folderData) return;
  const q = document.getElementById("folder-search").value.trim().toLowerCase();
  const match = it => !q || it.name.toLowerCase().includes(q);
  const folders = folderData.folders.filter(match);
  const files = folderData.files.filter(match);

  if (!folders.length && !files.length) {
    body.innerHTML = `<tr class="empty-row"><td colspan="4">${q ? "No files match your search." : "No Excel files in this folder."}</td></tr>`;
    return;
  }
  body.innerHTML =
    folders.map(f => `
      <tr class="folder-item" data-type="folder" data-path="${escHtml(f.path)}">
        <td>📁 ${escHtml(f.name)}</td>
        <td>${escHtml(f.modified)}</td>
        <td>—</td>
        <td><button class="btn btn-outline btn-sm" type="button">Open</button></td>
      </tr>`).join("") +
    files.map(f => `
      <tr class="folder-item" data-type="file" data-path="${escHtml(f.path)}" data-name="${escHtml(f.name)}">
        <td>📗 ${escHtml(f.name)}</td>
        <td>${escHtml(f.modified)}</td>
        <td>${f.size_kb} KB</td>
        <td><button class="btn btn-primary btn-sm" type="button">Select</button></td>
      </tr>`).join("");

  body.querySelectorAll("tr.folder-item").forEach(tr => {
    tr.addEventListener("click", () => {
      if (tr.dataset.type === "folder") {
        document.getElementById("folder-search").value = "";
        loadFolder(tr.dataset.path);
      } else {
        selectFolderExcel(tr, tr.dataset.path, tr.dataset.name);
      }
    });
  });
}

async function selectFolderExcel(tr, path, name) {
  if (selectFolderExcel.busy) return;
  selectFolderExcel.busy = true;
  tr.classList.add("loading");
  showAlert(`Uploading '${name}'...`, "success");
  try {
    const res = await fetch("/api/excel/from-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    const ok = await handleExcelLoaded(res);
    if (ok) closeFolderPicker();
  } catch (e) {
    showAlert(networkError("uploading the Excel", e), "error");
  } finally {
    tr.classList.remove("loading");
    selectFolderExcel.busy = false;
  }
}

document.getElementById("btn-success-bp")?.addEventListener("click", openFolderPicker);
document.getElementById("folder-modal-close")?.addEventListener("click", closeFolderPicker);
document.getElementById("folder-refresh")?.addEventListener("click", () => loadFolder(folderPath));
document.getElementById("folder-up")?.addEventListener("click", () => loadFolder(folderData?.parent || ""));
document.getElementById("folder-search")?.addEventListener("input", renderFolder);
document.getElementById("folder-modal")?.addEventListener("click", (e) => {
  if (e.target.id === "folder-modal") closeFolderPicker();   // click outside the box closes it
});

// Excel chip + "Upload" step illa: Excel choose pannadhum Verify & Send direct-aa (check + details popup)
function renderExcelChip() {
  document.getElementById("excel-chip-area").innerHTML = "";
}

async function runFiltration() {
  if (!currentBatchId) {
    showAlert("Please upload an Excel file first.", "error");
    return false;
  }

  try {
    const res = await fetch(`/api/excel/batch/${currentBatchId}/filter`, { method: "POST" });
    const data = await readJson(res);
    if (!res.ok) {
      showAlert(data.error || "Checking the Excel failed.", "error");
      return false;
    }

    const allIssues = [...uploadSkippedRows, ...(data.issues || [])]
      .sort((a, b) => (a.row ?? 1e9) - (b.row ?? 1e9));
    // Verify & Send popup: PDF Not Found / Other Problems tiles + list (page-la kaattaadhu)
    const isMiss = i => /not found in the Boarding Pass folder|deleted or moved|matches more than one/i.test(i.reason || "");
    const missRows = allIssues.filter(isMiss), otherRows = allIssues.filter(i => !isMiss(i));
    lastCheck = {
      total: (Number(data.total_excel_count) || 0) + uploadSkippedRows.length,
      ready: Number(data.after_filter_count) || 0,
      miss: missRows.length,
      other: otherRows.length,
      missRows,
      otherRows,
    };

    hideIssues();
    loadBoardingPassCounts();
    return true;
  } catch (e) {
    showAlert(networkError("checking the Excel against the folder", e), "error");
    return false;
  }
}

// Verify & Send: Boarding Pass folder-oda check panni, appuram details popup
async function verifyAndShow() {
  const btn = document.getElementById("btn-show");
  if (btn.disabled) return;
  const html = btn.innerHTML;
  btn.disabled = true;
  btn.textContent = "Checking…";
  try {
    if (await runFiltration()) {
      const box = document.getElementById("alert-box");   // pazhaya "Excel uploaded" alert popup mela theriyaadhu
      if (box) { clearTimeout(showAlert._t); box.innerHTML = ""; }
      await openShowOverlay();
    }
  } finally {
    btn.innerHTML = html;
    btn.disabled = !currentBatchId;
  }
}

document.getElementById("btn-show").addEventListener("click", verifyAndShow);

// ---------------------------------------------------------------------------
// Boarding Pass bulk upload & Folder Refresh
// ---------------------------------------------------------------------------
const bpInput = document.getElementById("bp-input");
const bpDrop = document.getElementById("bp-drop");
const btnSyncBp = document.getElementById("btn-sync-bp");

if (btnSyncBp) {
  btnSyncBp.addEventListener("click", async () => {
    const label = btnSyncBp.querySelector(".rf-t") || btnSyncBp;
    btnSyncBp.disabled = true;
    btnSyncBp.classList.add("spin");
    label.textContent = "Scanning…";
    try {
      const res = await fetch("/api/boardingpass/sync", { method: "POST" });
      const data = await readJson(res);
      if (!res.ok) {
        showAlert("Could not refresh the folder: " + (data.error || `HTTP ${res.status}`), "error");
      } else {
        showAlert(data.message || "Folder refreshed successfully.", data.drive_error ? "error" : "success");
      }
      await loadBoardingPassCounts();
    } catch (e) {
      showAlert(networkError("refreshing the folder", e), "error");
    } finally {
      btnSyncBp.disabled = false;
      btnSyncBp.classList.remove("spin");
      label.textContent = "Refresh Folder";
    }
  });
}

if (bpDrop && bpInput) {
  bpDrop.addEventListener("click", () => bpInput.click());

  bpInput.addEventListener("change", async () => {
    if (!bpInput.files.length) return;
    const fd = new FormData();
    Array.from(bpInput.files).forEach(f => fd.append("files", f));
    showAlert("Uploading boarding passes to folder...", "success");

    try {
      const res = await fetch("/api/boardingpass/upload", { method: "POST", body: fd });
      const data = await res.json();
      let msg = `${data.added} boarding pass file(s) saved to Boarding_Pass folder.`;
      if (data.skipped_duplicate.length) msg += ` ${data.skipped_duplicate.length} duplicate(s) skipped.`;
      if (data.invalid_format.length) msg += ` ${data.invalid_format.length} file(s) had an invalid name format.`;
      showAlert(msg, data.added ? "success" : "error");
      loadBoardingPassCounts();
    } catch (e) {
      showAlert("Network / server error while uploading boarding passes.", "error");
    }
    bpInput.value = "";
  });
}

// Boarding pass list: which PDFs are in the folder and who they were sent to.
// Auto-refreshes every 10 seconds so newly uploaded (Drive-synced) PDFs show up.
let bpFiles = [];
let bpFilter = "all";
let bpLoading = false;
let bpFileSel = "";   // "All files" picker: choose panna Excel-oda passengers (Web Checkin / Boarding Pass maadhiri)
const bpPickHost = document.getElementById("bp-file");
function bpChoose(v) {
  bpFileSel = v || ""; bpFiles = [];
  if (bpDl) bpDl.set(bpFileSel);
  if (bpX) bpX.disabled = !bpFileSel;
  renderBoardingPassList(); loadBoardingPassCounts(true);
}
const bpPick = bpPickHost && window.AshFilePick ? AshFilePick(bpPickHost, { align: "right", onChange: bpChoose }) : null;
// Web Checkin maadhiri: All files pakkathula Download (choose panna file-oda Excel) + X (All files-ku thirumba)
const bpDl = bpPick && window.AshFileDownload ? AshFileDownload(bpPickHost, (v) => {
  const u = `/api/manual/files/${encodeURIComponent(v)}/export`;
  return window.ASH && ASH.url ? ASH.url(u) : u;
}) : null;
const bpX = (() => {
  if (!bpPick) return null;
  const b = document.createElement("button");
  b.type = "button"; b.className = "bp-x"; b.disabled = true;
  b.title = "Clear file - show All files"; b.setAttribute("aria-label", "Clear file");
  b.innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  (bpPickHost.nextElementSibling || bpPickHost).insertAdjacentElement("afterend", b);
  b.addEventListener("click", () => { if (!bpFileSel) return; bpPick.setValue(""); bpChoose(""); });
  return b;
})();

function bpEsc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtDate(s) {
  // "2026-11-07" -> "07-11-2026", "2026-11-07 10:20:30" -> "07-11-2026 10:20"
  if (!s) return "";
  const [d, t] = s.split(" ");
  const [y, m, day] = d.split("-");
  return `${day}-${m}-${y}` + (t ? " " + t.slice(0, 5) : "");
}

// Details (row click): icon-oda chinna boxes
const BP_SV = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">${d}</svg>`;
const BP_IC = {
  user: BP_SV('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>'),
  phone: BP_SV('<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z"/>'),
  cal: BP_SV('<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>'),
  pnr: BP_SV('<path d="M3 9V7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2a3 3 0 0 0 0 6v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2a3 3 0 0 0 0-6z"/><path d="M13 5v2M13 11v2M13 17v2"/>'),
  pdf: BP_SV('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 15h6M9 18h4"/>'),
  eye: BP_SV('<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
  send: BP_SV('<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>'),
};
const bpItem = (ic, label, val, cls) =>
  `<div class="bp-di${cls ? " " + cls : ""}"><i>${BP_IC[ic]}</i><span><small>${label}</small><b>${val}</b></span></div>`;
// PNR: saved SPNR, illana PDF name-la irundhu ('Name_PNR_AMD.pdf')
const bpPnr = (f) => f.spnr || ((/_([A-Za-z0-9]{5,8})_[A-Za-z]{3}\.pdf$/i.exec(f.file_name || "") || [])[1] || "").toUpperCase();

function renderBoardingPassList() {
  const body = document.getElementById("bp-list-body");
  if (!body) return;
  const q = (document.getElementById("bp-search")?.value || "").trim().toLowerCase();

  const rows = bpFiles.filter(f => {
    // All files list: Pending mattum (Success / Failed tile click panna mattum adhu); file choose panna ellaa passengers-um
    if (!bpFileSel && bpFilter === "all" && (f.status === "Sent" || f.status === "Failed")) return false;
    if (bpFilter !== "all" && f.status !== bpFilter) return false;
    if (!q) return true;
    return [f.file_name, f.spnr, f.sent_to_name, f.sent_to_phone, formatPhone(f.sent_to_phone), f.last5]
      .some(v => (v || "").toLowerCase().includes(q));
  });

  if (!rows.length) {
    const filtered = q || bpFilter !== "all";
    body.innerHTML = filtered
      ? esRow(5, "search", "No matches", `No ${bpFileSel ? "passengers" : "boarding pass files"} match this filter.`)
      : bpFileSel ? esRow(5, "file", "No passengers in this file", "Choose another file from the list.")
      : esRow(5, "file", "No boarding passes yet", "Boarding pass PDFs appear here after they are downloaded.");
    return;
  }

  const badge = { Sent: "badge-success", Failed: "badge-failed", Pending: "badge-pending", NoPdf: "badge-failed" };
  const label = { Sent: "Success", Failed: "Failed", Pending: "Pending", NoPdf: "No PDF" };  // Success = WhatsApp message sent
  const dash = '<span class="bp-dash">—</span>';
  const chev = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
  // Row-la File / Sent To / Status mattum; click panna keezha details (Web Checkin maadhiri)
  body.innerHTML = rows.map((f, i) => {
    const key = bpEsc(String(f.id ?? f.file_name));
    const open = bpOpen.has(String(f.id ?? f.file_name));
    return `
    <tr class="bp-row${open ? " open" : ""}" data-k="${key}" tabindex="0" aria-expanded="${open}">
      <td>${i + 1}</td>
      <td class="bp-file">${bpEsc(f.file_name)}${f.file_exists ? "" : ' <span class="bp-missing" title="File not found in folder">missing</span>'}</td>
      <td>${bpEsc(f.sent_to_name) || dash}</td>
      <td><span class="badge ${badge[f.status]}">${label[f.status]}</span></td>
      <td class="bp-tg-c"><button class="bp-tg" type="button" tabindex="-1" aria-label="Details">${chev}</button></td>
    </tr>
    <tr class="bp-det" data-k="${key}"${open ? "" : " hidden"}><td colspan="5"><div class="bp-dinfo">
      <div class="bp-dgrid">
        ${bpItem("phone", "Phone", bpEsc(formatPhone(f.sent_to_phone)) || bpEsc(f.sent_to_phone) || dash)}
        ${bpItem("cal", "Sent Date", bpEsc(fmtDate(f.sent_date)) || dash)}
        ${bpItem("pnr", "PNR", bpPnr(f) ? `<span class="bp-pnr">${bpEsc(bpPnr(f))}</span>` : dash)}
        ${f.file_exists ? "" : bpItem("pdf", "PDF", "Not found in folder", "bad")}
      </div>
      ${f.file_exists ? `<div class="bp-acts"><a class="bp-view" target="_blank" href="/api/boardingpass/file/${encodeURIComponent(f.file_name)}">${BP_IC.eye}<span>View PDF</span></a>${f.status === "Pending" ? `<button type="button" class="bp-view bp-send" data-file="${bpEsc(f.file_name)}" title="Send to the phone number given on the Boarding Pass page">${BP_IC.send}<span>Send</span></button>` : ""}</div>` : ""}
    </div></td></tr>`;
  }).join("");
}

var bpOpen = new Set();   // open aana rows (refresh aanaalum open-aave irukkum)
document.getElementById("bp-list-body")?.addEventListener("click", (e) => {
  const sb = e.target.closest(".bp-send");   // Pending row: Boarding Pass page phone-ku anuppa -> Cancel / Confirm popup
  if (sb) { if (window.waRowSend) window.waRowSend({ file: sb.dataset.file }, sb); return; }
  const tr = e.target.closest("tr.bp-row");
  if (!tr || e.target.closest("a")) return;
  const k = tr.dataset.k, det = tr.nextElementSibling;
  const open = !tr.classList.contains("open");
  tr.classList.toggle("open", open);
  tr.setAttribute("aria-expanded", open);
  if (det && det.classList.contains("bp-det")) { det.hidden = !open; det.classList.toggle("anim", open); }
  open ? bpOpen.add(k) : bpOpen.delete(k);
});
document.getElementById("bp-list-body")?.addEventListener("keydown", (e) => {
  if ((e.key === "Enter" || e.key === " ") && e.target.matches("tr.bp-row")) { e.preventDefault(); e.target.click(); }
});

async function loadManualFiles() {   // All files list (Send Message page-la upload panna Excels)
  if (!bpPick) return;
  try {
    const res = await fetch("/api/manual/files", { cache: "no-store" });
    const data = await readJson(res);
    if (!res.ok) return;
    const list = data.files || [];
    if (bpFileSel && !list.some((f) => String(f.id) === bpFileSel)) { bpPick.setValue(""); bpChoose(""); }
    bpPick.set(list.map((f) => ({ v: String(f.id), name: f.name, at: f.at, badge: "#" + f.id, kind: /^Single Upload/.test(f.name) ? "one" : "xl",
      sub: `${f.total} passenger${f.total === 1 ? "" : "s"} · ${f.sent} sent${f.failed ? ` · ${f.failed} failed` : ""}` })));
  } catch (e) { /* list illaamaiyum page odum */ }
}

async function loadBoardingPassCounts(force) {
  if (bpLoading && !force) return;
  bpLoading = true;
  const want = bpFileSel;
  loadManualFiles();
  try {
    const res = await fetch(want ? `/api/manual/files/${want}` : "/api/boardingpass/list", { cache: "no-store" });
    const data = await readJson(res);
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    if (want !== bpFileSel) return;   // idhukkulla vera file choose pannitaanga
    bpFiles = data.files || [];
    const tl = document.querySelectorAll(".bp-tile small");
    if (tl.length > 1) { tl[0].textContent = want ? "Passengers in file" : "Total in folder"; tl[1].textContent = want ? "Pending" : "Unsent"; }
    const h = document.querySelector(".bp-bar h3"); if (h) h.textContent = want ? "File Passengers" : "Boarding Pass Files";
    document.getElementById("bp-available").textContent = data.available;
    document.getElementById("bp-total").textContent = data.total;
    const count = s => bpFiles.filter(f => f.status === s).length;
    document.getElementById("bp-f-all").textContent = bpFiles.length - (want ? 0 : count("Sent") + count("Failed"));
    document.getElementById("bp-f-pending").textContent = count("Pending");
    document.getElementById("bp-f-sent").textContent = count("Sent");
    document.getElementById("bp-f-failed").textContent = count("Failed");
    renderBoardingPassList();
    document.getElementById("bp-last-updated").textContent =
      "● Live · updated " + new Date().toLocaleTimeString();
  } catch (e) {
    const el = document.getElementById("bp-last-updated");
    if (el) {
      el.textContent = "⚠ Could not refresh — retrying…";
      el.title = e.message;   // hover shows the real reason (e.g. database not reachable)
    }
    const body = document.getElementById("bp-list-body");
    if (body && !bpFiles.length) {
      body.innerHTML = `<tr class="empty-row"><td colspan="7" style="color:var(--c-be123c, #be123c);">⚠ ${escHtml(e.message)}</td></tr>`;
    }
  } finally {
    bpLoading = false;
  }
}

document.querySelectorAll(".bp-filter").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".bp-filter").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    bpFilter = btn.dataset.filter;
    renderBoardingPassList();
  });
});
document.getElementById("bp-search")?.addEventListener("input", renderBoardingPassList);

loadBoardingPassCounts();
setInterval(() => {
  if (!document.hidden) loadBoardingPassCounts();
}, 10000);

// ---------------------------------------------------------------------------
// Full screen "Show" overlay for matched records
// ---------------------------------------------------------------------------
async function openShowOverlay() {
  if (!currentBatchId) return;
  try {
    const res = await fetch(`/api/excel/batch/${currentBatchId}/matched`);
    const data = await readJson(res);
    if (!res.ok || !Array.isArray(data)) {
      showAlert("Could not load matched records: " + (data.error || `HTTP ${res.status}`), "error");
      return;
    }
    matchedRecords = data;
  } catch (e) {
    showAlert(networkError("loading the matched records", e), "error");
    return;
  }
  if (!matchedRecords.length) {
    showAlert("No passengers are ready to send. Check the problem list in the popup.", "error");
  }

  // Pre-select all matched records by default
  selectedRecordIds = new Set(matchedRecords.map(r => r.RecordId));
  const selectAllCb = document.getElementById("select-all");
  if (selectAllCb) selectAllCb.checked = true;

  renderFsTable();
  updateWaPreview();
  paintCheck();
  document.getElementById("fs-overlay").classList.add("open");
}

// Boarding Pass "Verify & Run" maadhiri: File name + 1 Excel check counts
function paintCheck() {
  const c = lastCheck || { total: matchedRecords.length, ready: matchedRecords.length, miss: 0, other: 0 };
  const set = (id, n) => {
    const el = document.getElementById(id);
    el.textContent = n;
    el.closest(".vf-stat").classList.toggle("zero", !n && id !== "vfTotal");
  };
  set("vfTotal", c.total); set("vfReady", c.ready); set("vfMiss", c.miss); set("vfOther", c.other);
  document.getElementById("vfSub").textContent =
    `File: ${currentExcelFileName || "Excel"} · ${c.ready} ready to send`;
  const bad = c.miss + c.other;
  document.getElementById("vfNote").textContent = bad
    ? `${bad} row(s) will not be sent. Click the PDF Not Found / Other Problems box to see the reason for each row.`
    : "";
  // Default: anuppa ready irundhaa Ready to Send list, illaattaa problem list
  vfShow(c.ready ? "ready" : c.miss ? "miss" : c.other ? "other" : "ready");
}

// Tile click: Ready to Send = anuppa pora list; PDF Not Found / Other Problems = andha rows + reason
function vfShow(v) {
  const c = lastCheck || {};
  document.querySelectorAll(".vf-stat[data-v]").forEach(t => t.classList.toggle("sel", t.dataset.v === v));
  const titles = { ready: "Ready to Send", miss: "PDF Not Found — will NOT be sent", other: "Other Problems — will NOT be sent" };
  document.getElementById("vfListT").textContent = titles[v];
  document.getElementById("vfRecips").hidden = v !== "ready";
  document.getElementById("vfIssues").hidden = v === "ready";
  if (v === "ready") return;
  const rows = (v === "miss" ? c.missRows : c.otherRows) || [];
  document.getElementById("vfIssueBody").innerHTML = rows.length ? rows.map(i => `
    <tr>
      <td>${i.row ? escHtml(i.row) : "—"}</td>
      <td>${escHtml(i.name) || "—"}</td>
      <td style="white-space:nowrap;">${escHtml(formatPhone(i.phone)) || escHtml(i.phone) || "—"}</td>
      <td>${escHtml(i.file) || "—"}</td>
      <td class="issue-reason">${escHtml(i.reason)}</td>
    </tr>`).join("") : '<tr class="empty-row"><td colspan="5">No rows here.</td></tr>';
}
document.querySelectorAll(".vf-stat[data-v]").forEach(t => {
  t.addEventListener("click", () => vfShow(t.dataset.v));
  t.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); vfShow(t.dataset.v); } });
});

function renderFsTable() {
  const body = document.getElementById("fs-table-body");
  if (!matchedRecords.length) {
    body.innerHTML = '<tr class="empty-row"><td colspan="6">No matched records available to send.</td></tr>';
  } else {
    body.innerHTML = matchedRecords.map(r => `
      <tr>
        <td>${r.FirstName}</td>
        <td>${r.LastName}</td>
        <td style="white-space:nowrap;">${formatPhone(r.PhoneNumber)}</td>
        <td>${r.SPNR || ""}</td>
        <td>${r.DocumentName} <button class="view-link" data-file="${r.DocumentName}">View</button></td>
        <td style="text-align:center;">
          <input type="checkbox" class="row-check" data-id="${r.RecordId}" ${selectedRecordIds.has(r.RecordId) ? "checked" : ""}>
        </td>
      </tr>`).join("");
  }

  body.querySelectorAll(".view-link").forEach(btn => {
    btn.addEventListener("click", () => {
      document.getElementById("pdf-modal-title").textContent = btn.dataset.file;
      document.getElementById("pdf-frame").src = ASH.url(`/api/boardingpass/file/${encodeURIComponent(btn.dataset.file)}`);
      document.getElementById("pdf-modal").classList.add("open");
    });
  });

  body.querySelectorAll(".row-check").forEach(cb => {
    cb.addEventListener("change", () => {
      const id = Number(cb.dataset.id);
      if (cb.checked) selectedRecordIds.add(id); else selectedRecordIds.delete(id);
      const selectAllCb = document.getElementById("select-all");
      if (selectAllCb) {
        selectAllCb.checked = selectedRecordIds.size === matchedRecords.length;
      }
      updateSelectedCountLabel();
    });
  });
  updateSelectedCountLabel();
}

function updateSelectedCountLabel() {
  document.getElementById("selected-count-label").textContent = `${selectedRecordIds.size} selected`;
  document.getElementById("fs-footer-info").textContent =
    `${matchedRecords.length} matched recipient(s) — ${selectedRecordIds.size} selected to send.`;
}

document.getElementById("select-all").addEventListener("change", (e) => {
  if (e.target.checked) {
    selectedRecordIds = new Set(matchedRecords.map(r => r.RecordId));
  } else {
    selectedRecordIds.clear();
  }
  renderFsTable();
  document.getElementById("select-all").checked = e.target.checked;
});

document.getElementById("fs-close").addEventListener("click", () => {
  document.getElementById("fs-overlay").classList.remove("open");
});
document.getElementById("fs-overlay").addEventListener("click", (e) => {   // popup veliya click = close
  if (e.target.id === "fs-overlay") e.target.classList.remove("open");
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    document.getElementById("fs-overlay").classList.remove("open");
  }
});

function closePdfModal() {
  const modal = document.getElementById("pdf-modal");
  if (modal) modal.classList.remove("open");
  const frame = document.getElementById("pdf-frame");
  if (frame) frame.src = "";
}

const pdfCloseBtn = document.getElementById("pdf-close");
if (pdfCloseBtn) pdfCloseBtn.addEventListener("click", closePdfModal);

const pdfCloseX = document.getElementById("pdf-modal-close-x");
if (pdfCloseX) pdfCloseX.addEventListener("click", closePdfModal);

const pdfModalBackdrop = document.getElementById("pdf-modal");
if (pdfModalBackdrop) {
  pdfModalBackdrop.addEventListener("click", (e) => {
    if (e.target.id === "pdf-modal") {
      closePdfModal();
    }
  });
}

// ---------------------------------------------------------------------------
// Rich text editor toolbar
// ---------------------------------------------------------------------------
document.querySelectorAll(".editor-toolbar button[data-cmd]").forEach(btn => {
  btn.addEventListener("click", () => {
    document.execCommand(btn.dataset.cmd, false, null);
    document.getElementById("editor-body").focus();
  });
});
document.getElementById("font-name").addEventListener("change", (e) => {
  document.execCommand("fontName", false, e.target.value);
  document.getElementById("editor-body").focus();
});
document.getElementById("font-size").addEventListener("change", (e) => {
  document.execCommand("fontSize", false, e.target.value);
  document.getElementById("editor-body").focus();
});

document.querySelectorAll(".tag-insert").forEach(btn => {
  btn.addEventListener("click", () => {
    const tag = btn.dataset.tag;
    const editor = document.getElementById("editor-body");
    editor.focus();
    document.execCommand("insertText", false, tag);
    updateWaPreview();
  });
});

const editorBodyEl = document.getElementById("editor-body");
const waPreviewTextEl = document.getElementById("wa-preview-text");

// Default WhatsApp message (*text* = bold in WhatsApp)
const DEFAULT_MESSAGE =
  "*🙏 Jaya Jaya Shankara! 🙏*\n" +
  "*Hara Hara Shankara!*\n\n" +
  "*Namaskaram!*\n\n" +
  "*Your boarding pass is attached.*\n\n" +
  "*Wishing you a safe, comfortable, and spiritually fulfilling journey. " +
  "May the divine grace and blessings of HH Sri Moolamnaya Sarvagna Sri Kanchi " +
  "Kamakoti Peetadhipati Jagadguru Sri Shankaracharya Swamigal always be with you!*\n\n" +
  "*🙏 Jaya Jaya Shankara! Hara Hara Shankara! 🙏*";

function setDefaultMessage() {
  if (editorBodyEl) {
    editorBodyEl.innerText = DEFAULT_MESSAGE;
    updateWaPreview();
  }
}

function escapeHtml(s) {
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Render WhatsApp-style formatting: *bold*, _italic_, ~strike~
function formatWaText(text) {
  return escapeHtml(text)
    .replace(/\*([^*\n]+)\*/g, "<b>$1</b>")
    .replace(/(^|\W)_([^_\n]+)_(?=\W|$)/g, "$1<i>$2</i>")
    .replace(/~([^~\n]+)~/g, "<s>$1</s>")
    .replace(/\n/g, "<br>");
}

function updateWaPreview() {
  if (editorBodyEl && waPreviewTextEl) {
    const text = (editorBodyEl.innerText || "").trim();
    if (text) {
      waPreviewTextEl.innerHTML = formatWaText(editorBodyEl.innerText);
    } else {
      waPreviewTextEl.innerHTML = '<span style="color:#8696a0; font-style:italic;">Your message content will appear here...</span>';
    }
  }
}

if (editorBodyEl) {
  editorBodyEl.addEventListener("input", updateWaPreview);
  setDefaultMessage();
}

// ---------------------------------------------------------------------------
// Send WhatsApp Messages
// ---------------------------------------------------------------------------
document.getElementById("btn-send").addEventListener("click", async () => {
  const content = document.getElementById("editor-body").innerText.trim();

  if (!selectedRecordIds.size) {
    showAlert("Please select at least one recipient to send.", "error");
    return;
  }

  const btn = document.getElementById("btn-send");
  btn.disabled = true;
  btn.textContent = "Sending WhatsApp Messages...";

  try {
    const res = await fetch("/api/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        content: content,
        record_ids: Array.from(selectedRecordIds),
      }),
    });
    const data = await readJson(res);
    if (!res.ok) {
      showAlert(data.error || "Sending failed.", "error");
    } else {
      const failed = (data.details || []).filter(d => d.status === "Failed");
      const skipped = (data.details || []).filter(d => String(d.status || "").startsWith("Skipped"));
      let msg = `Messages processed: ${data.success_count} sent successfully, ${data.failed_count} failed.`;
      if (skipped.length) msg += ` ${skipped.length} skipped (already sent).`;
      if (failed.length) msg += " See the problem list below for each failure.";
      if ((data.moved_excels || []).length) msg += ` Excel moved to "Waas Sent Success" folder: ${data.moved_excels.join(", ")}.`;
      showAlert(msg, data.failed_count === 0 ? "success" : "error");

      // Show each failed message with its reason
      const byId = Object.fromEntries(matchedRecords.map(r => [r.RecordId, r]));
      showIssues("Messages that FAILED", failed.map(d => {
        const r = byId[d.record_id] || {};
        return {
          row: r.RowNo,
          name: d.passenger || `${r.FirstName || ""} ${r.LastName || ""}`.trim(),
          phone: d.to || r.PhoneNumber,
          file: d.pdf_file || r.DocumentName,
          reason: d.info || "WhatsApp API did not accept the message",
        };
      }));
      document.getElementById("fs-overlay").classList.remove("open");

      // Reset state for next batch
      currentBatchId = null;
      matchedRecords = [];
      selectedRecordIds.clear();
      document.getElementById("count-strip").style.display = "none";
      document.getElementById("excel-chip-area").innerHTML = "";
      document.getElementById("to-display").value = "";
      document.getElementById("btn-show").disabled = true;
      setDefaultMessage();
      loadBoardingPassCounts();
    }
  } catch (e) {
    console.error("Send failed:", e);
    showAlert(networkError("sending messages", e) + " Check the History page before sending again.", "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Send WhatsApp Message";
  }
});
