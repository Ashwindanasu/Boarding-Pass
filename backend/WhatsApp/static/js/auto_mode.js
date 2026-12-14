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
    const c = d.counts || {};
    const total = c.total || 0, sent = c.success || 0, pend = c.pending || 0, fail = c.failed || 0;
    document.getElementById("auto-total").textContent = total;
    document.getElementById("auto-sent").textContent = sent;
    document.getElementById("auto-pending").textContent = pend;
    document.getElementById("auto-failed").textContent = fail;
    const pct = total ? Math.round(((total - pend) / total) * 100) : 0;
    document.getElementById("auto-bar").style.width = pct + "%";
    document.getElementById("auto-pct").textContent = pct + "%";
    const cnt = document.getElementById("auto-count");
    cnt.textContent = !total ? "" : pend ? `${pend} pending` : "All done";
    cnt.classList.toggle("done", !!total && !pend);

    const allRows = d.rows || [];
    const q = (window.WA_SEARCH || "").toLowerCase();
    const hit = (r) => !q || [r.pnr, r.last_name, r.first_name, r.phone, r.file, r.pdf]
      .some((v) => String(v || "").toLowerCase().includes(q));
    const rows = (filter === "all" ? allRows : allRows.filter(r =>
      filter === "failed" ? (r.state === "failed" || r.state === "stopped") : r.state === filter)).filter(hit);
    const list = document.getElementById("auto-list");
    if (!rows.length && allRows.length) {
      list.innerHTML = `<div class="auto-empty"><div>No ${FILTER_NAME[filter] || ""} passengers</div></div>`;
      return;
    }
    if (!rows.length) {
      list.innerHTML = `<div class="auto-empty">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M17.8 19.2 16 11l3.5-3.5C21 6 21.5 4 21 3c-1-.5-3 0-4.5 1.5L13 8 4.8 6.2c-.5-.1-.9.1-1.1.5l-.3.5c-.2.5-.1 1 .3 1.3L9 12l-2 3H4l-1 1 3 2 2 3 1-1v-3l3-2 3.5 5.3c.3.4.8.5 1.3.3l.5-.2c.4-.3.6-.7.5-1.2z"/></svg>
        <div>No automatic passengers yet</div></div>`;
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
          ? `<span class="acount" data-at="${r.send_at}" data-skew="${(r.now || 0) - Date.now() / 1000}"></span>` : ""}<small>${esc(r.note)}</small></span>
        <span class="anote">${esc(r.note)}</span>
      </div>`;
    }).join("");
  }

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
  const wanted = new URLSearchParams(location.search).get("mode") === "auto" ? "auto" : (store.get() || "manual");
  setMode(wanted === "auto" ? "auto" : "manual", false);
})();
