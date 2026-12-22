/* Empty state (Web Checkin / Boarding Pass maadhiri) */
const ES_IC = {
  plane: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>',
  file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 13h6M9 17h4"/></svg>',
  clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
};
const esHtml = (ic, t, s) => `<div class="es"><div class="es-ic${ic === "plane" ? " plane" : ""}">${ES_IC[ic] || ""}</div><b>${t}</b>${s ? `<div>${s}</div>` : ""}</div>`;
const esRow = (cols, ic, t, s) => `<tr class="es-row"><td colspan="${cols}">${esHtml(ic, t, s)}</td></tr>`;
// WhatsApp Sender: Manual | Automatic switch (every page) + Automatic queue view.
// Manual is off when a Web Checkin / Boarding Pass upload was Automatic (server says "locked").
(function () {
  const sw = document.getElementById("mode-switch");
  const autoView = document.getElementById("auto-view");
  const manualView = document.getElementById("manual-view");
  if (!sw || !autoView || !manualView) return;

  const KEY = "wa_mode";
  const LOCK_TIP = "Manual is off — Automatic upload is active";
  const manualBtn = sw.querySelector('[data-mode="manual"]');
  let locked = sw.dataset.locked === "1";
  let mode = "manual";
  let timer = null;

  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const phone = v => (typeof formatPhone === "function" ? formatPhone(v) : String(v ?? "")) || "—";
  const store = {
    get() { try { return localStorage.getItem(KEY); } catch (_) { return null; } },
    set(v) { try { localStorage.setItem(KEY, v); } catch (_) { /* ignore */ } },
  };

  function applyLock() {
    manualBtn.setAttribute("aria-disabled", locked ? "true" : "false");
    manualBtn.title = locked ? LOCK_TIP : "";
    manualBtn.classList.toggle("locked", locked);
    sw.dataset.locked = locked ? "1" : "0";
  }

  function setMode(m, remember) {
    if (locked) m = "auto";
    mode = m;
    sw.querySelectorAll(".mode-btn").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
    autoView.hidden = m !== "auto";
    manualView.hidden = m === "auto";
    const tabs = document.querySelector(".topnav .tabs");   // Automatic = queue mattum (Dashboard / Send / History illa)
    if (tabs) { tabs.style.opacity = m === "auto" ? "0" : ""; tabs.style.pointerEvents = m === "auto" ? "none" : ""; }
    document.querySelector(".topnav")?.classList.toggle("auto-mode", m === "auto");   // phone: empty tab row illa
    if (remember && !locked) store.set(m);
    clearInterval(timer);
    if (m === "auto") {
      load();
      timer = setInterval(() => { if (!document.hidden) load(); }, 15000);
    }
  }

  const PILL = {
    success: ["ok", "Sent"],
    pending: ["warn", "Pending"],
    failed: ["err", "Failed"],
    stopped: ["off", "Not sent"],
  };

  let filter = "all", lastData = null;
  // "All files" picker: indha upload panna Excel-oda passengers mattum
  let fileSel = "";
  const fileHost = document.getElementById("auto-file");
  const filePick = fileHost && window.AshFilePick
    ? AshFilePick(fileHost, { align: "right", onChange: (v) => { fileSel = v; if (lastData) render(lastData); } }) : null;
  const fileDl = filePick && window.AshFileDownload
    ? AshFileDownload(fileHost, (v) => "/@portal/settings/records/export?" + (v ? "file_id=" + v : "kind=auto")) : null;
  // All Process toggle ON-la save aana (innum odaadha) files: amber colour; choose panna Run button
  (function heldCss() {
    const st = document.createElement("style");
    st.textContent = `.held-box{display:flex;flex-direction:column;align-items:center;gap:10px;padding:34px 18px;text-align:center;
      border:1.5px dashed #fcd34d;border-radius:16px;background:rgba(245,158,11,.07);margin:6px 0}
      .held-box b{font-size:1rem;color:#92400e}.held-box small{color:#b45309;font-size:.82rem}
      .held-run{display:inline-flex;align-items:center;gap:8px;height:40px;padding:0 22px;border:0;border-radius:12px;cursor:pointer;color:#fff;
      font-weight:800;font-size:.88rem;font-family:inherit;background:var(--grad,linear-gradient(135deg,#4f3c99,#3e87c7 50%,#18bcd4));
      box-shadow:0 6px 16px rgba(59,111,182,.28)}.held-run:disabled{opacity:.6;cursor:default}.held-run svg{width:15px;height:15px}
      .held-err{color:#be123c;font-size:.82rem;font-weight:700}`;
    document.head.appendChild(st);
  })();
  let heldFiles = [];
  function heldItems() {
    return heldFiles.filter((h) => !D.from || ((x) => x >= D.from && x <= (D.to || D.from))(String(h.at || "").slice(0, 10)))
      .map((h) => ({ v: String(h.id), name: h.name || "File #" + h.id, at: h.at || "", badge: "#" + h.id, held: true,
                     extra: (h.gate ? "Waiting for Run · " : "Saved · not run · ") + (h.kind === "checkin" ? "Web Checkin · " : "Boarding Pass · ")
                            + h.count + " passenger" + (h.count === 1 ? "" : "s") }));
  }
  function fileItems(rows) {
    const m = new Map();
    rows.forEach((r) => {
      if (!r.file_id) return;
      const k = String(r.file_id);
      const f = m.get(k) || { v: k, name: r.file || "File #" + k, at: r.file_at || "", badge: "#" + k, n: 0 };
      f.n++; m.set(k, f);
    });
    const wait = new Set(heldItems().map((h) => h.v));   // Step Run toggle ON file (rows irundhaalum) -> amber + Run
    return [...m.values()].map(({ n, ...f }) => ({ ...f, held: wait.has(f.v),
                                                   extra: (wait.has(f.v) ? "Waiting for Run · " : "") + n + " passenger" + (n > 1 ? "s" : "") }))
      .concat(heldItems().filter((h) => !m.has(h.v))).sort((a, b) => b.v - a.v);
  }

  // Date filter (Records page maadhiri): presets + calendar From - To. Excel upload date (file_at) vechu filter
  const D = { from: "", to: "" };
  const dateHost = document.getElementById("auto-date");
  (function datePicker() {
    if (!dateHost) return;
    const CAL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
    dateHost.innerHTML = `<button type="button" class="wdp-btn" aria-haspopup="dialog" aria-expanded="false">${CAL}<span class="wdp-txt">All dates</span>
        <svg class="chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="wdp-pop" role="dialog" aria-label="Choose dates" hidden>
        <div class="wdp-presets">
          <button type="button" data-p="">All dates</button><button type="button" data-p="today">Today</button>
          <button type="button" data-p="yesterday">Yesterday</button><button type="button" data-p="7d">Last 7 days</button>
          <button type="button" data-p="month">This month</button><button type="button" data-p="lastmonth">Last month</button>
        </div>
        <div class="wdp-cal">
          <div class="wdp-head"><button type="button" class="wdp-nav" data-nav="-1" aria-label="Previous month">‹</button>
            <b class="wdp-month"></b><button type="button" class="wdp-nav" data-nav="1" aria-label="Next month">›</button></div>
          <div class="wdp-week"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
          <div class="wdp-days"></div>
        </div>
        <div class="wdp-foot"><button type="button" class="wdp-b ghost" data-clear>Clear</button>
          <button type="button" class="wdp-b" data-apply>Apply</button><span class="wdp-sel"></span></div>
      </div>`;
    const q = (s) => dateHost.querySelector(s);
    const btn = q(".wdp-btn"), pop = q(".wdp-pop");
    const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    const iso = (d) => d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0");
    const pd = (v) => new Date(+v.slice(0, 4), +v.slice(5, 7) - 1, +v.slice(8, 10));
    const shortTxt = (v, year) => { const d = pd(v); return d.getDate() + " " + MON[d.getMonth()] + (year ? " " + d.getFullYear() : ""); };
    const rangeTxt = (r) => {
      if (!r.from) return "All dates";
      const to = r.to || r.from;
      if (to === r.from) return shortTxt(r.from, true);
      return shortTxt(r.from, r.from.slice(0, 4) !== to.slice(0, 4)) + " – " + shortTxt(to, true);
    };
    function preset(p) {
      const n = new Date(), y = n.getFullYear(), m = n.getMonth(), d = n.getDate();
      if (p === "today") return { from: iso(n), to: iso(n) };
      if (p === "yesterday") { const t = iso(new Date(y, m, d - 1)); return { from: t, to: t }; }
      if (p === "7d") return { from: iso(new Date(y, m, d - 6)), to: iso(n) };
      if (p === "month") return { from: iso(new Date(y, m, 1)), to: iso(new Date(y, m + 1, 0)) };
      if (p === "lastmonth") return { from: iso(new Date(y, m - 1, 1)), to: iso(new Date(y, m, 0)) };
      return { from: "", to: "" };
    }
    let draft = { from: "", to: "" }, view = new Date();
    function draw() {
      const y = view.getFullYear(), m = view.getMonth(), today = iso(new Date());
      q(".wdp-month").textContent = MONTH[m] + " " + y;
      const first = new Date(y, m, 1), start = new Date(y, m, 1 - ((first.getDay() + 6) % 7));
      const lo = draft.from, hi = draft.to || draft.from;
      let html = "";
      for (let i = 0; i < 42; i++) {
        const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), v = iso(day);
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
      q(".wdp-sel").textContent = !draft.from ? "Pick a start day"
        : !draft.to ? rangeTxt(draft) + " · now pick the end day" : rangeTxt(draft);
      const cur = JSON.stringify(draft);
      dateHost.querySelectorAll(".wdp-presets button").forEach((b) => b.classList.toggle("on", JSON.stringify(preset(b.dataset.p)) === cur));
    }
    function place() {   // screen-kulla irukkura maadhiri
      pop.style.left = ""; pop.style.right = "0px";
      const r = pop.getBoundingClientRect();
      if (r.left < 12) pop.style.right = (r.left - 12) + "px";
    }
    function open() {
      draft = { ...D };
      view = draft.from ? pd(draft.from) : new Date(); view.setDate(1);
      pop.hidden = false; btn.setAttribute("aria-expanded", "true");
      draw(); place();
    }
    function close() { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); }
    btn.addEventListener("click", () => (pop.hidden ? open() : close()));
    pop.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      if (b.dataset.p !== undefined) { draft = preset(b.dataset.p); if (draft.from) { view = pd(draft.from); view.setDate(1); } draw(); }
      else if (b.dataset.nav) { view = new Date(view.getFullYear(), view.getMonth() + +b.dataset.nav, 1); draw(); }
      else if (b.dataset.d) {
        const v = b.dataset.d;
        if (!draft.from || draft.to) draft = { from: v, to: "" };   // first click = From
        else if (v < draft.from) draft = { from: v, to: draft.from };   // second click = To
        else draft = { from: draft.from, to: v };
        draw();
      }
      else if (b.hasAttribute("data-clear")) { draft = { from: "", to: "" }; draw(); }
      else if (b.hasAttribute("data-apply")) {
        D.from = draft.from; D.to = draft.from ? (draft.to || draft.from) : "";
        q(".wdp-txt").textContent = rangeTxt(D);
        btn.classList.toggle("on", !!D.from);
        close(); btn.focus();
        if (lastData) render(lastData);
      }
    });
    document.addEventListener("click", (e) => { if (!pop.hidden && !e.composedPath().includes(dateHost)) close(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !pop.hidden) { close(); btn.focus(); } });
    window.addEventListener("resize", () => { if (!pop.hidden) place(); });
  })();
  // r.file_at = "YYYY-MM-DDTHH:MM:SS" (Excel upload time). Date filter illa-na ellaam.
  const dateOk = (r) => !D.from || ((d) => d && d >= D.from && d <= (D.to || D.from))(String(r.file_at || "").slice(0, 10));
  const FILTER_NAME = { success: "sent", pending: "pending", failed: "failed" };
  document.querySelectorAll(".auto-stats .astat[data-f]").forEach(card => {
    const pick = () => {
      filter = (filter === card.dataset.f && card.dataset.f !== "all") ? "all" : card.dataset.f;
      document.querySelectorAll(".auto-stats .astat[data-f]").forEach(c => c.classList.toggle("on", c.dataset.f === filter));
      if (lastData) render(lastData);
    };
    card.addEventListener("click", pick);
    card.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } });
  });

  function render(d) {
    lastData = d;
    heldFiles = d.held_files || [];
    const everyRow = (d.rows || []).filter(dateOk);   // date filter: andha dates-la upload aana files mattum
    if (filePick) filePick.set(fileItems(everyRow));
    const held = fileSel ? heldItems().find((h) => h.v === fileSel) : null;
    if (fileSel && !held && !everyRow.some((r) => String(r.file_id) === fileSel)) fileSel = "";
    if (held) { heldView(held); return; }
    if (fileDl) fileDl.set(fileSel);
    let c = d.counts || {};
    if (fileSel || D.from) {   // counts for the chosen file / dates only
      const mine = fileSel ? everyRow.filter((r) => String(r.file_id) === fileSel) : everyRow;
      c = { total: mine.length, success: mine.filter((r) => r.state === "success").length,
            failed: mine.filter((r) => r.state === "failed" || r.state === "stopped").length };
      c.pending = c.total - c.success - c.failed;
    }
    const total = c.total || 0, sent = c.success || 0, pend = c.pending || 0, fail = c.failed || 0;
    document.getElementById("auto-total").textContent = total;
    document.getElementById("auto-sent").textContent = sent;
    document.getElementById("auto-pending").textContent = pend;
    document.getElementById("auto-failed").textContent = fail;
    const pct = total ? Math.round(((total - pend) / total) * 100) : 0;
    document.getElementById("auto-bar").style.width = pct + "%";
    document.getElementById("auto-pct").textContent = pct + "%";
    const cnt = document.getElementById("auto-count");
    cnt.textContent = !total ? "" : pend ? `${pend} pending` : "";   // ellaam mudinjaa badge illa (All done kaattaadhu)
    cnt.classList.toggle("done", !!total && !pend);

    const allRows = fileSel ? everyRow.filter((r) => String(r.file_id) === fileSel) : everyRow;
    const q = (window.WA_SEARCH || "").toLowerCase();
    const hit = (r) => !q || [r.pnr, r.last_name, r.first_name, r.phone, r.file, r.pdf]
      .some((v) => String(v || "").toLowerCase().includes(q));
    const rows = (filter === "all" ? allRows : allRows.filter(r =>
      filter === "failed" ? (r.state === "failed" || r.state === "stopped") : r.state === filter)).filter(hit);
    const list = document.getElementById("auto-list");
    if (!allRows.length && D.from && (d.rows || []).length) {
      list.innerHTML = esHtml("search", "No passengers in these dates", "Choose other dates to see more.");
      return;
    }
    if (!rows.length && allRows.length) {
      list.innerHTML = esHtml("search", `No ${FILTER_NAME[filter] || ""} passengers`, "Choose another status to see more.");
      return;
    }
    if (!rows.length) {
      list.innerHTML = esHtml("plane", "No automatic passengers yet", "Passengers appear here when their boarding pass is downloaded.");
      return;
    }
    list.innerHTML = `<div class="arow ahead-row">
        <span>#</span><span>PNR</span><span>Last Name</span><span>Phone</span><span>Excel File / Uploaded</span><span>Sent File</span><span>Status</span>
      </div>` + rows.map((r, i) => {
      const [cls, label] = PILL[r.state] || PILL.pending;
      const name = (r.last_name || "").trim() || "—";
      const sent = r.pdf
        ? `<span class="asent"><b title="${esc(r.pdf)}">${esc(r.pdf)}</b>
             <a class="aview" href="/api/boardingpass/file/${encodeURIComponent(r.pdf)}" target="_blank" rel="noopener" title="Open the PDF">
               <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>View</a></span>`
        : `<span class="asent none">—</span>`;
      return `<div class="arow">
        <span class="anum">${i + 1}</span>
        <span class="apnr">${esc(r.pnr) || "—"}</span>
        <span class="aname">${esc(name)}</span>
        <span class="aphone">${esc(phone(r.phone))}</span>
        <span class="afile"><b title="${esc(r.file)}">${esc(r.file) || "—"}</b><small>${esc(r.uploaded)}</small></span>
        ${sent}
        <span class="astatus"><span class="apill ${cls}">${label}</span>${r.send_at && r.state === "pending"
          ? `<span class="acount" data-at="${r.send_at}" data-skew="${(r.now || 0) - Date.now() / 1000}"></span>` : ""}<small>${esc(r.note)}</small>${r.state === "failed" && window.waRetryBtn ? waRetryBtn(r.pnr, r.last_name) : ""}</span>
        <span class="anote">${esc(r.note)}</span>
      </div>`;
    }).join("");
  }

  function heldView(h) {   // held file: rows illa - Run button mattum (Retry illa)
    if (fileDl) fileDl.set(fileSel);
    ["auto-total", "auto-sent", "auto-pending", "auto-failed"].forEach((id) => { document.getElementById(id).textContent = 0; });
    document.getElementById("auto-bar").style.width = "0%";
    document.getElementById("auto-pct").textContent = "0%";
    document.getElementById("auto-count").textContent = "";
    const src = heldFiles.find((x) => String(x.id) === h.v) || {};
    document.getElementById("auto-list").innerHTML = `<div class="held-box">
        <b>${esc(h.name)} — ${src.gate ? "waiting for Run" : "saved, WhatsApp not sent"}</b>
        <small>${src.gate ? "The WhatsApp Sender toggle is ON for this file. Press Run to send WhatsApp to everyone in this file; the next steps follow at the set times."
                          : esc(h.extra) + ". Press Run to send WhatsApp to everyone in this file (boarding passes must be downloaded first on the Boarding Pass page)."}</small>
        <button type="button" class="held-run" data-held="${esc(h.v)}" data-kind="${esc(src.kind || "bp")}">
          <svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>Run</button>
        <span class="held-err"></span></div>`;
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest(".held-run");
    if (!b || !autoView.contains(b)) return;
    b.disabled = true;
    const err = b.parentNode.querySelector(".held-err"); err.textContent = "";
    try {
      const r = await fetch("/api/held/run", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body: JSON.stringify({ file_id: Number(b.dataset.held), kind: b.dataset.kind }) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.error || "Could not start this file");
      b.innerHTML = "Started";
      setTimeout(load, 1500);
    } catch (x) { err.textContent = x.message; b.disabled = false; }
  });

  // Countdown: "Sends in 02:35" (every second, no reload)
  function tickCounts() {
    document.querySelectorAll(".acount[data-at]").forEach((el) => {
      const left = Math.round(+el.dataset.at - (Date.now() / 1000 + +(el.dataset.skew || 0)));
      if (left <= 0) { el.textContent = "Sending now…"; el.classList.add("now"); return; }
      const h = Math.floor(left / 3600), m = Math.floor(left % 3600 / 60), sec = left % 60;
      const two = (n) => String(n).padStart(2, "0");
      el.textContent = "Sends in " + (h ? `${h}:${two(m)}:${two(sec)}` : `${two(m)}:${two(sec)}`);
      el.classList.remove("now");
    });
  }
  setInterval(tickCounts, 1000);

  document.addEventListener("wa-search", () => { if (lastData) render(lastData); });

  async function load() {
    try {
      const res = await fetch("/api/auto/status");
      const d = await res.json();
      if (!res.ok || d.error) {
        document.getElementById("auto-list").innerHTML =
          `<div class="auto-empty err"><div>${esc(d.error || "Could not load the automatic list.")}</div></div>`;
        return;
      }
      if (!!d.locked !== locked) {
        locked = !!d.locked;
        applyLock();
        if (locked && mode !== "auto") { setMode("auto"); return; }
      }
      render(d);
      tickCounts();
    } catch (e) {
      document.getElementById("auto-list").innerHTML =
        `<div class="auto-empty err"><div>Could not reach the app. Is app.py still running?</div></div>`;
    }
  }

  sw.addEventListener("click", e => {
    const b = e.target.closest(".mode-btn");
    if (!b || b.getAttribute("aria-disabled") === "true" || b.dataset.mode === mode) return;
    setMode(b.dataset.mode, true);
  });

  applyLock();
  sw.style.display = "none";   // Manual / Automatic switch remove: eppovum Manual; Automatic upload active-na (locked) queue thaanaa varum
  const wanted = new URLSearchParams(location.search).get("mode") === "auto" ? "auto" : "manual";
  setMode(wanted === "auto" ? "auto" : "manual", false);
})();
