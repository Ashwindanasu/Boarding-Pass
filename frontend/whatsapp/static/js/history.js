/* esHtml / esRow (empty state): auto_mode.js-la irukku (adhu indha file-ku munnaadi load aagum) */
let allHistory = [];
let shownRows = [];                 // rows after the time filter + search (what the Excel export contains)
let range = { from: null, to: null, label: "All", quick: "all" };
let fileSel = "";                   // "All files" picker: indha upload panna Excel-oda PNRs mattum
let filePick = null;

function initFilePick() {
  const host = $("hist-file");
  if (!host || !window.AshFilePick) return;
  // file select panna: andha file-oda ella messages-um theriya time range "All"
  filePick = AshFilePick(host, { onChange: (v) => { fileSel = v; if (v && range.quick !== "all") setQuickRange("all"); else applyFilters(); } });
  const files = new Map();
  allHistory.forEach((r) => (r.Files || []).forEach((f) => {
    const k = String(f.id);
    const x = files.get(k) || { v: k, name: f.name || "File #" + k, at: f.at || "", badge: "#" + k, n: 0 };
    x.n++; files.set(k, x);
  }));
  filePick.set([...files.values()].sort((a, b) => b.v - a.v)
    .map(({ n, ...f }) => ({ ...f, extra: n + " message" + (n > 1 ? "s" : "") })));
  host.style.display = files.size ? "" : "none";
}
const inFile = (r) => !fileSel || (r.Files || []).some((f) => String(f.id) === fileSel);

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

// ---- Date filter: Records / Automatic page maadhiri (presets + calendar From - To) ----
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const PRESETS = [["all", "All dates"], ["today", "Today"], ["yesterday", "Yesterday"], ["hour", "Last 1 hour"],
                 ["7d", "Last 7 days"], ["month", "This month"], ["lastmonth", "Last month"]];
const PNAME = Object.fromEntries(PRESETS);
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const pday = (v) => new Date(+v.slice(0, 4), +v.slice(5, 7) - 1, +v.slice(8, 10));
const shortTxt = (v, year) => { const d = pday(v); return d.getDate() + " " + MON[d.getMonth()] + (year ? " " + d.getFullYear() : ""); };
const daysTxt = (f, t) => !f ? "All dates" : (t || f) === f ? shortTxt(f, true)
  : shortTxt(f, f.slice(0, 4) !== t.slice(0, 4)) + " – " + shortTxt(t, true);

function presetDays(p) {   // preset -> { from, to } days ("YYYY-MM-DD")
  const n = new Date(), y = n.getFullYear(), m = n.getMonth(), d = n.getDate();
  if (p === "today" || p === "hour") return { from: isoDay(n), to: isoDay(n) };
  if (p === "yesterday") { const t = isoDay(new Date(y, m, d - 1)); return { from: t, to: t }; }
  if (p === "7d") return { from: isoDay(new Date(y, m, d - 6)), to: isoDay(n) };
  if (p === "month") return { from: isoDay(new Date(y, m, 1)), to: isoDay(new Date(y, m + 1, 0)) };
  if (p === "lastmonth") return { from: isoDay(new Date(y, m - 1, 1)), to: isoDay(new Date(y, m, 0)) };
  return { from: "", to: "" };
}

// Time: "HH:MM" (24h). Full day = 00:00 - 23:59
const FULL = { f: "00:00", t: "23:59" };
const atTime = (day, hm, end) => { const d = pday(day); d.setHours(+hm.slice(0, 2), +hm.slice(3, 5), end ? 59 : 0, end ? 999 : 0); return d; };
const hm12 = (hm) => { const h = +hm.slice(0, 2); return `${pad(h % 12 || 12)}:${hm.slice(3, 5)} ${h < 12 ? "AM" : "PM"}`; };
const timesTxt = (t) => !t || (t.f === FULL.f && t.t === FULL.t) ? "" : `${hm12(t.f)} – ${hm12(t.t)}`;

// kind = preset name ("today" / "hour" / "all" ...) -> range; days = custom { from, to } (preset illa);
// times = { f, t } From / To time (illana full day)
function setQuickRange(kind, days, times) {
  const now = new Date();
  times = times && times.f && times.t ? times : FULL;
  const tl = timesTxt(times) ? `_${times.f}-${times.t}`.replace(/:/g, "") : "";
  if (kind === "hour") {
    range = { from: new Date(now.getTime() - 3600 * 1000), to: now, label: `Last_1_Hour_${dayText(now)}`, quick: kind, days: presetDays(kind) };
  } else if (kind && kind !== "all") {
    const d = presetDays(kind);
    range = { from: atTime(d.from, times.f), to: atTime(d.to, times.t, true), quick: kind, days: d, times,
              label: `${PNAME[kind].replace(/ /g, "_")}_${dayText(pday(d.from))}` + (d.to !== d.from ? `_to_${dayText(pday(d.to))}` : "") + tl };
  } else if (days && days.from) {
    const to = days.to || days.from;
    range = { from: atTime(days.from, times.f), to: atTime(to, times.t, true), quick: null, days: { from: days.from, to }, times,
              label: dayText(pday(days.from)) + (to !== days.from ? `_to_${dayText(pday(to))}` : "") + tl };
  } else {
    range = { from: null, to: null, label: "All", quick: "all", days: { from: "", to: "" } };
  }
  if (range.from && range.to && range.from > range.to) [range.from, range.to] = [range.to, range.from];
  datePick.show();
  applyFilters();
}

const datePick = (function () {
  const host = $("hist-date");
  const CAL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
  host.innerHTML = `<button type="button" class="wdp-btn" aria-haspopup="dialog" aria-expanded="false">${CAL}<span class="wdp-txt">All dates</span>
      <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
    <div class="wdp-pop" role="dialog" aria-label="Choose dates" hidden>
      <div class="wdp-presets">${PRESETS.map(([k, t]) => `<button type="button" data-p="${k}">${t}</button>`).join("")}</div>
      <div class="wdp-cal">
        <div class="wdp-head"><button type="button" class="wdp-nav" data-nav="-1" aria-label="Previous month">‹</button>
          <b class="wdp-month"></b><button type="button" class="wdp-nav" data-nav="1" aria-label="Next month">›</button></div>
        <div class="wdp-week"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
        <div class="wdp-days"></div>
      </div>
      <div class="wdp-time">
        <div class="wt-title"><i><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></i><span>Time<small>Optional · default full day</small></span></div>
        <div class="wt-row">${["f", "t"].map((k) => `<div class="wt" data-k="${k}"><span class="wt-l">${k === "f" ? "From" : "To"}</span>
          <span class="wt-in"><input class="wt-h" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="${k === "f" ? "From" : "To"} hour"><b>:</b>
          <input class="wt-m" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="${k === "f" ? "From" : "To"} minute">
          <span class="wt-ap"><button type="button" data-ap="AM">AM</button><button type="button" data-ap="PM">PM</button></span></span></div>`).join(
          '<span class="wt-to"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg></span>')}</div>
      </div>
      <div class="wdp-foot"><button type="button" class="wdp-b ghost" data-clear>Clear</button>
        <button type="button" class="wdp-b ghost" data-cancel>Cancel</button>
        <button type="button" class="wdp-b" data-apply>Apply</button><span class="wdp-sel"></span></div>
    </div>`;
  const q = (sel) => host.querySelector(sel);
  const btn = q(".wdp-btn"), pop = q(".wdp-pop");
  let draft = { from: "", to: "", p: "all", ft: FULL.f, tt: FULL.t }, view = new Date();
  const label = (p, f, t, tm) => p === "hour" ? "Last 1 hour" : !f ? "All dates"
    : (p && p !== "all" ? `${PNAME[p]} · ${daysTxt(f, t)}` : daysTxt(f, t)) + (timesTxt(tm) ? ` · ${timesTxt(tm)}` : "");
  // Time row: Hour (1-12) : Minute + AM / PM  <->  draft.ft / draft.tt ("HH:MM" 24h)
  function drawTime() {
    const off = draft.p === "hour" || !draft.from;   // Last 1 hour / All dates -> time thevai illa
    host.querySelector(".wdp-time").classList.toggle("off", off);
    host.querySelectorAll(".wt").forEach((w) => {
      const hm = draft[w.dataset.k + "t"], h = +hm.slice(0, 2);
      const hi = w.querySelector(".wt-h"), mi = w.querySelector(".wt-m");
      if (document.activeElement !== hi) hi.value = pad(h % 12 || 12);
      if (document.activeElement !== mi) mi.value = hm.slice(3, 5);
      hi.disabled = mi.disabled = off;
      w.querySelectorAll("[data-ap]").forEach((b) => { b.classList.toggle("on", (h < 12) === (b.dataset.ap === "AM")); b.disabled = off; });
    });
  }
  function setTime(k, h12, m, pm) {
    const h = (h12 % 12) + (pm ? 12 : 0);
    draft[k + "t"] = `${pad(h)}:${pad(m)}`;
  }

  function draw() {
    const y = view.getFullYear(), m = view.getMonth(), today = isoDay(new Date());
    q(".wdp-month").textContent = MONTH[m] + " " + y;
    const first = new Date(y, m, 1), start = new Date(y, m, 1 - ((first.getDay() + 6) % 7));
    const lo = draft.from, hi = draft.to || draft.from;
    let html = "";
    for (let i = 0; i < 42; i++) {
      const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), v = isoDay(day);
      const c = ["wdp-d"];
      if (day.getMonth() !== m) c.push("out");
      if (v > today) c.push("fut");
      if (v === today) c.push("now");
      if (lo && v >= lo && v <= hi) c.push("in");
      if (v === lo) c.push("s");
      if (v === hi && lo) c.push("e");
      html += `<button type="button" class="${c.join(" ")}" data-d="${v}" aria-label="${shortTxt(v, true)}">${day.getDate()}</button>`;
    }
    q(".wdp-days").innerHTML = html;
    q(".wdp-sel").textContent = draft.p === "hour" ? "Last 1 hour" : !draft.from ? (draft.p === "all" ? "All dates" : "Pick a start day")
      : !draft.to ? daysTxt(draft.from) + " · now pick the end day" : daysTxt(draft.from, draft.to);
    host.querySelectorAll(".wdp-presets button").forEach((b) => b.classList.toggle("on", b.dataset.p === draft.p));
    const tt = timesTxt({ f: draft.ft, t: draft.tt });
    if (tt && draft.from && draft.p !== "hour") q(".wdp-sel").textContent += " · " + tt;
    drawTime();
  }
  function place() {   // filter bar-la left side: popup left-la start, screen-kku veliya poonaa ulla thallum
    pop.style.left = "0px"; pop.style.right = "auto";
    const r = pop.getBoundingClientRect(), over = r.right - (window.innerWidth - 12);
    if (over > 0) pop.style.left = -Math.min(over, r.left - 12) + "px";
  }
  function open() {
    const d = range.days || { from: "", to: "" };
    const t = range.times || FULL;
    draft = { from: d.from, to: d.to, p: range.quick || "", ft: t.f, tt: t.t };
    view = draft.from ? pday(draft.from) : new Date(); view.setDate(1);
    pop.hidden = false; btn.setAttribute("aria-expanded", "true");
    draw(); place();
  }
  function close() { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); }
  btn.addEventListener("click", () => (pop.hidden ? open() : close()));
  pop.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.p !== undefined) {
      draft = { ...draft, ...presetDays(b.dataset.p), p: b.dataset.p };
      if (b.dataset.p === "all") { draft.ft = FULL.f; draft.tt = FULL.t; }
      if (draft.from) { view = pday(draft.from); view.setDate(1); }
      draw();
    } else if (b.dataset.nav) { view = new Date(view.getFullYear(), view.getMonth() + +b.dataset.nav, 1); draw(); }
    else if (b.dataset.d) {
      const v = b.dataset.d;
      if (!draft.from || draft.to) draft = { ...draft, from: v, to: "", p: "" };             // first click = From
      else if (v < draft.from) draft = { ...draft, from: v, to: draft.from, p: "" };          // second click = To
      else draft = { ...draft, from: draft.from, to: v, p: "" };
      draw();
    } else if (b.dataset.ap) {
      const w = b.closest(".wt"), k = w.dataset.k, hm = draft[k + "t"];
      setTime(k, +hm.slice(0, 2) % 12 || 12, +hm.slice(3, 5), b.dataset.ap === "PM");
      draw();
    } else if (b.hasAttribute("data-cancel")) { close(); btn.focus(); }   // onnum maaraadhu
    else if (b.hasAttribute("data-clear")) { draft = { from: "", to: "", p: "all", ft: FULL.f, tt: FULL.t }; draw(); }
    else if (b.hasAttribute("data-apply")) {
      close(); btn.focus();
      const times = { f: draft.ft, t: draft.tt };
      if (draft.p) setQuickRange(draft.p, null, times);
      else setQuickRange(null, { from: draft.from, to: draft.to || draft.from }, times);
    }
  });
  pop.addEventListener("input", (e) => {   // Hour / Minute type pannalaam
    const el = e.target;
    if (!el.matches(".wt-h, .wt-m")) return;
    el.value = el.value.replace(/[^0-9]/g, "").slice(0, 2);
    const w = el.closest(".wt"), k = w.dataset.k, hm = draft[k + "t"], n = parseInt(el.value, 10);
    const pm = +hm.slice(0, 2) >= 12;
    if (el.matches(".wt-h") && n >= 1 && n <= 12) setTime(k, n, +hm.slice(3, 5), pm);
    if (el.matches(".wt-m") && n >= 0 && n <= 59) setTime(k, +hm.slice(0, 2) % 12 || 12, n, pm);
    draw();
  });
  pop.addEventListener("focusout", (e) => { if (e.target.matches(".wt-h, .wt-m")) setTimeout(drawTime, 0); });
  document.addEventListener("click", (e) => { if (!pop.hidden && !e.composedPath().includes(host)) close(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !pop.hidden) { close(); btn.focus(); } });
  window.addEventListener("resize", () => { if (!pop.hidden) place(); });
  return {
    show() {   // button-la ippo irukkura filter
      const d = range.days || {};
      q(".wdp-txt").textContent = label(range.quick, d.from, d.to, range.times);
      btn.classList.toggle("on", range.quick !== "all");
    },
  };
})();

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
  shownRows = allHistory.filter((r) => inRange(r) && matchesSearch(r, q) && inFile(r));

  const success = shownRows.filter((r) => r.Status === "Success").length;
  $("hist-total").textContent = shownRows.length;
  $("hist-success").textContent = success;
  $("hist-failed").textContent = shownRows.length - success;
  const fname = fileSel && filePick ? document.querySelector("#hist-file .afp-txt").textContent : "";
  $("showing-text").textContent = `Showing ${rangeText()}` + (q ? ` · search "${q}"` : "") + (fname ? ` · file ${fname}` : "");
  render(shownRows);
}

function render(rows) {
  const body = $("history-body");
  if (!rows.length) {
    body.innerHTML = esRow(9, "clock", "No history yet", "WhatsApp messages sent in this time range will show here.");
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
      <td><span class="badge ${badgeClass}">${esc(r.Status)}</span>${r.Status !== "Success" && window.waRetryBtn ? "<br>" + waRetryBtn(r.PNR, r.LastName) : ""}</td>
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
    initFilePick();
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

$("history-search").addEventListener("input", applyFilters);
$("btn-export").addEventListener("click", exportExcel);

loadHistory();
