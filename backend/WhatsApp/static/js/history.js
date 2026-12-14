let allHistory = [];
let shownRows = [];                 // rows after the time filter + search (what the Excel export contains)
let range = { from: null, to: null, label: "All", quick: "all" };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pad = (n) => String(n).padStart(2, "0");

// Date -> "2026-11-21T14:05" (value for <input type="datetime-local">, local time)
const toInputValue = (d) =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
// Date -> "21-11-2026 14:05"
const toText = (d) =>
  `${pad(d.getDate())}-${pad(d.getMonth() + 1)}-${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
const dayText = (d) => `${pad(d.getDate())}-${pad(d.getMonth() + 1)}-${d.getFullYear()}`;

function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
function endOfDay(d) { const x = new Date(d); x.setHours(23, 59, 59, 999); return x; }

function setQuickRange(kind) {
  const now = new Date();
  if (kind === "today") {
    range = { from: startOfDay(now), to: endOfDay(now), label: `Today_${dayText(now)}`, quick: kind };
  } else if (kind === "yesterday") {
    const y = new Date(now); y.setDate(y.getDate() - 1);
    range = { from: startOfDay(y), to: endOfDay(y), label: `Yesterday_${dayText(y)}`, quick: kind };
  } else if (kind === "hour") {
    range = { from: new Date(now.getTime() - 3600 * 1000), to: now, label: `Last_1_Hour_${dayText(now)}`, quick: kind };
  } else {
    range = { from: null, to: null, label: "All", quick: "all" };
  }
  $("range-from").value = range.from ? toInputValue(range.from) : "";
  $("range-to").value = range.to ? toInputValue(range.to) : "";
  applyFilters();
}

function applyCustomRange() {
  const fromVal = $("range-from").value, toVal = $("range-to").value;
  let from = fromVal ? new Date(fromVal) : null;
  let to = toVal ? new Date(toVal) : null;
  if (from && to && from > to) {          // swap if From is after To
    [from, to] = [to, from];
    $("range-from").value = toInputValue(from);
    $("range-to").value = toInputValue(to);
  }
  if (to) to = new Date(to.getTime() + 59999);   // the "To" minute is included
  const label = `${from ? toText(from) : "Start"}_to_${to ? toText(to) : "Now"}`.replace(/[: ]/g, "-");
  range = { from, to, label, quick: null };
  applyFilters();
}

function inRange(r) {
  if (!range.from && !range.to) return true;
  if (!r.SentISO) return false;
  const t = new Date(r.SentISO);          // "YYYY-MM-DDTHH:MM:SS" without offset = local time
  return (!range.from || t >= range.from) && (!range.to || t <= range.to);
}

function matchesSearch(r, q) {
  if (!q) return true;
  return [r.FirstName, r.LastName, r.PhoneNumber, formatPhone(r.PhoneNumber), r.PNR, r.ProductName]
    .some((v) => String(v || "").toLowerCase().includes(q));
}

function rangeText() {
  if (!range.from && !range.to) return "All time";
  return `${range.from ? toText(range.from) : "Start"} → ${range.to ? toText(range.to) : "Now"}`;
}

function applyFilters() {
  const q = $("history-search").value.trim().toLowerCase();
  shownRows = allHistory.filter((r) => inRange(r) && matchesSearch(r, q));
  document.querySelectorAll(".time-filter .quick .btn").forEach((b) =>
    b.classList.toggle("active", b.dataset.range === range.quick));

  const success = shownRows.filter((r) => r.Status === "Success").length;
  $("hist-total").textContent = shownRows.length;
  $("hist-success").textContent = success;
  $("hist-failed").textContent = shownRows.length - success;
  $("showing-text").textContent = `Showing ${rangeText()}` + (q ? ` · search "${q}"` : "");
  render(shownRows);
}

function render(rows) {
  const body = $("history-body");
  if (!rows.length) {
    body.innerHTML = '<tr class="empty-row"><td colspan="9">No history found for this time range.</td></tr>';
    return;
  }
  body.innerHTML = rows.map((r) => {
    const badgeClass = r.Status === "Success" ? "badge-success" : "badge-failed";
    return `<tr>
      <td>${esc(r.FirstName)}</td>
      <td>${esc(r.LastName)}</td>
      <td style="white-space:nowrap;">${esc(formatPhone(r.PhoneNumber))}</td>
      <td style="white-space:nowrap;">${esc(r.PNR)}</td>
      <td style="max-width:260px;">${esc((r.Content || "").replace(/<[^>]*>/g, " ").slice(0, 140))}</td>
      <td>${esc(r.PdfFileName)}</td>
      <td>${esc(r.ProductName)}</td>
      <td><span class="badge ${badgeClass}">${esc(r.Status)}</span></td>
      <td style="white-space:nowrap;">${esc(r.SentDate)}</td>
    </tr>`;
  }).join("");
}

async function loadHistory() {
  $("history-body").innerHTML = '<tr class="empty-row"><td colspan="9">Loading...</td></tr>';
  try {
    const res = await fetch("/api/history");
    allHistory = await res.json();
    if (!Array.isArray(allHistory)) throw new Error(allHistory.error || "Bad response");
    setQuickRange("today");               // page opens on Today
  } catch (e) {
    $("history-body").innerHTML =
      '<tr class="empty-row"><td colspan="9">Could not load history. Check the database connection.</td></tr>';
  }
}

async function exportExcel() {
  const btn = $("btn-export");
  if (!shownRows.length) { alert("No rows to download for this time range / search."); return; }
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "Preparing...";
  try {
    const res = await fetch("/api/history/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids: shownRows.map((r) => r.Id), range_text: rangeText(), file_label: range.label }),
    });
    if (!res.ok) {
      let msg = "Download failed.";
      try { msg = (await res.json()).error || msg; } catch (e) {}
      throw new Error(msg);
    }
    const blob = await res.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `WhatsApp_History_${range.label.replace(/[^A-Za-z0-9_.-]+/g, "_")}.xlsx`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  } catch (e) {
    alert(e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
}

document.querySelectorAll(".time-filter .quick .btn").forEach((b) =>
  b.addEventListener("click", () => setQuickRange(b.dataset.range)));
$("btn-range-filter").addEventListener("click", applyCustomRange);
$("history-search").addEventListener("input", applyFilters);
$("btn-export").addEventListener("click", exportExcel);

loadHistory();
