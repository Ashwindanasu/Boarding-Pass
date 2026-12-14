/* TeSePr: stylish "All files" picker (same look as Settings > Records).
   Used by Web Checkin, Boarding Pass, WhatsApp History and Flown.

   const fp = AshFilePick(hostElement, { all: "All files", onChange: v => ... });
   fp.set([{ v: "1015", name: "Book1.xlsx", at: "2026-11-26T11:37:00", sub: "3 passengers", badge: "#1015",
             kind: "xl" | "one" | "auto", top: true }]);      (top = pinned above the days)
   fp.value  -> selected value ("" = all files)
   fp.setValue(v)  (no onChange)
*/
(function () {
  const CSS = `
  .afp { position: relative; min-width: 0; font-family: inherit;
    --afp-card: var(--card, #fff); --afp-soft: var(--c-f8f9fd, #f8f9fd); --afp-line: var(--c-e5e8f1, #e5e8f1);
    --afp-line2: var(--c-d3d8e6, #d3d8e6); --afp-text: var(--c-0f172a, #0f172a); --afp-text2: var(--c-334155, #334155);
    --afp-muted: var(--c-64748b, #64748b); --afp-acc: var(--pri, var(--primary, var(--b1, #3b6fb6))); --afp-acc-soft: var(--c-eef0ff, var(--b1s, #e9f2fb)); }
  .afp-btn { display: inline-flex; align-items: center; gap: 8px; height: 38px; max-width: 340px; padding: 0 11px; border-radius: 11px;
    border: 1px solid var(--afp-line2); background: var(--afp-card); font-family: inherit; font-size: .8rem; font-weight: 700; color: var(--afp-text2);
    cursor: pointer; white-space: nowrap; transition: .15s ease; margin: 0; box-shadow: none; }
  .afp-btn svg { width: 15px; height: 15px; color: currentColor; flex: none; }
  .afp-btn { min-width: 210px; padding: 0 12px; border-radius: 12px; }
  .afp-btn .afp-chev { width: 14px; height: 14px; transition: transform .15s ease; margin-left: auto; }
  .afp-btn .afp-txt { overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .afp-btn:hover { border-color: var(--afp-acc); }
  .afp-btn:focus-visible { outline: none; border-color: var(--afp-acc); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .18); }
  .afp-btn[aria-expanded="true"] { border-color: var(--afp-acc); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .12); }
  .afp-btn[aria-expanded="true"] .afp-chev { transform: rotate(180deg); }
  .afp-btn.on { border-color: var(--afp-acc); background: var(--afp-acc-soft); color: var(--afp-acc); }
  .afp-btn.on svg { color: var(--afp-acc); }
  .afp-pop { position: absolute; top: calc(100% + 8px); left: 0; z-index: 60; width: 420px; max-width: calc(100vw - 24px);
    background: var(--afp-card); border: 1px solid var(--afp-line); border-radius: 16px; overflow: hidden; text-align: left;
    box-shadow: 0 24px 60px rgba(15, 23, 42, .18), 0 2px 6px rgba(15, 23, 42, .06); animation: afp-in .15s ease; }
  .afp.right .afp-pop { left: auto; right: 0; }
  .afp-pop[hidden] { display: none; }
  @keyframes afp-in { from { opacity: 0; transform: translateY(-4px); } to { opacity: 1; transform: none; } }
  .afp-find { display: flex; align-items: center; gap: 8px; margin: 10px; padding: 0 12px; height: 38px; border-radius: 10px;
    background: var(--afp-soft); border: 1px solid var(--afp-line); cursor: text; }
  .afp-find:focus-within { border-color: var(--afp-acc); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .14); }
  .afp-find svg { width: 15px; height: 15px; color: var(--afp-muted); flex: none; }
  .afp .afp-find input { flex: 1; min-width: 0; width: auto; height: 100%; margin: 0; padding: 0; border: 0 !important; outline: 0;
    box-shadow: none !important; background: transparent !important; font-family: inherit; font-size: .82rem; font-weight: 600; color: var(--afp-text);
    text-transform: none !important; letter-spacing: normal !important; min-height: 0; }
  .afp .afp-find input::placeholder { text-transform: none; letter-spacing: normal; color: var(--afp-muted); opacity: .8; }
  .afp-list { max-height: 340px; overflow-y: auto; padding: 0 8px 8px; overscroll-behavior: contain; }
  .afp-day { position: sticky; top: 0; z-index: 1; padding: 10px 8px 6px; background: var(--afp-card);
    font-size: .68rem; font-weight: 800; letter-spacing: .06em; text-transform: uppercase; color: var(--afp-muted); }
  .afp-day[hidden], .afp-item[hidden], .afp-none[hidden] { display: none; }
  .afp-item { display: flex; align-items: center; gap: 11px; width: 100%; margin: 0; padding: 8px 10px; border: 0; border-radius: 11px;
    background: none; text-align: left; cursor: pointer; font-family: inherit; color: var(--afp-text); transition: background .12s ease; box-shadow: none; }
  .afp-item:hover, .afp-item:focus-visible { background: var(--afp-soft); outline: none; }
  .afp-item:focus-visible { box-shadow: inset 0 0 0 2px var(--afp-acc); }
  .afp-item.on { background: var(--afp-acc-soft); }
  .afp-item.on b { color: var(--afp-acc); }
  .afp-ic { width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center; flex: none;
    font-size: .62rem; font-weight: 800; letter-spacing: .03em; }
  .afp-ic svg { width: 17px; height: 17px; }
  .afp-ic.xl { background: rgba(22, 163, 74, .13); color: #16a34a; }
  .afp-ic.one { background: rgba(217, 119, 6, .14); color: #d97706; font-size: .8rem; }
  .afp-ic.all, .afp-ic.auto { background: var(--afp-acc-soft); color: var(--afp-acc); }
  .afp-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .afp-main b { font-size: .84rem; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .afp-main small { font-size: .72rem; font-weight: 600; color: var(--afp-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .afp-id { flex: none; padding: 3px 8px; border-radius: 999px; background: var(--afp-soft); border: 1px solid var(--afp-line);
    font-size: .7rem; font-weight: 700; color: var(--afp-text2); }
  .afp-item.on .afp-id { background: var(--afp-acc); border-color: var(--afp-acc); color: #fff; }
  .afp-top { margin: 2px 0 4px; }
  /* held = All Process toggle ON-la save aana file (innum odala) - amber colour, Run press panna dhaan odum */
  .afp-item.held { background: rgba(245, 158, 11, .10); box-shadow: inset 3px 0 0 #f59e0b; }
  .afp-item.held:hover { background: rgba(245, 158, 11, .17); }
  .afp-item.held .afp-ic { background: rgba(245, 158, 11, .18); color: #d97706; }
  .afp-item.held small { color: #b45309; }
  .afp-item.held .afp-id { background: #fef3c7; border-color: #fcd34d; color: #92400e; }
  .afp-item.held.on .afp-id { background: #d97706; border-color: #d97706; color: #fff; }
  .afp-none { padding: 18px; text-align: center; font-size: .82rem; font-weight: 600; color: var(--afp-muted); }
  .afp-dl { display: inline-grid; place-items: center; width: 38px; height: 38px; flex: none; margin: 0; border-radius: 12px;
    border: 0; color: #fff; box-shadow: 0 6px 16px rgba(var(--b1rgb, 59, 111, 182), .28);   /* Flown Download maadhiri colour */
    background: linear-gradient(135deg, var(--b0, #4f3c99) 0%, var(--b2, #3e87c7) 50%, var(--b3, #18bcd4) 100%);
    text-decoration: none; transition: .15s ease; box-sizing: border-box; }
  .afp-dl svg { width: 17px; height: 17px; }
  .afp-dl.off { opacity: .45; cursor: not-allowed; box-shadow: none; }
  .afp-dl:not(.off):hover, .afp-dl:not(.off):focus-visible { color: #fff; filter: brightness(1.06); transform: translateY(-1px); outline: none; }
  @media (max-width: 600px) {
    .afp { position: static; flex: 1 1 100%; }
    .afp:has(+ .afp-dl) { flex-basis: calc(100% - 64px); min-width: 0; }   /* file picker + Download oru row-la (gap edhuvaa irundhaalum) */
    .afp:has(+ .afp-dl + .bp-x) { flex-basis: calc(100% - 112px); }
    .afp-dl { height: 42px; width: 42px; }
    .afp-btn { width: 100%; max-width: none; height: 42px; }
    .afp-pop { left: 0; right: 0; width: auto; max-width: none; }
    .afp.right .afp-pop { left: 0; }
    .afp-list { max-height: 55vh; }
    .afp-item { min-height: 50px; }
  }`;
  const SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">';
  const FILE = SV + '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>';
  const AUTO = SV + '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2.5M9 2h6"/></svg>';
  const SEARCH = SV + '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>';
  const CHEV = '<svg class="afp-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const pad = n => String(n).padStart(2, "0");
  const dk = d => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  // "2026-11-26T11:37:00" / "2026-11-26 11:37:00" -> local Date (no time zone change)
  function parse(at) {
    const m = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)/.exec(String(at || ""));
    return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5]) : null;
  }
  function dayLabel(d) {
    const now = new Date(), y = new Date(now); y.setDate(now.getDate() - 1);
    if (dk(d) === dk(now)) return "Today";
    if (dk(d) === dk(y)) return "Yesterday";
    return pad(d.getDate()) + " " + MON[d.getMonth()] + " " + d.getFullYear();
  }
  const timeTxt = d => { const h = d.getHours() % 12 || 12; return pad(h) + ":" + pad(d.getMinutes()) + " " + (d.getHours() < 12 ? "AM" : "PM"); };
  const kindOf = name => /\.(xlsx|xlsm|xls|csv)$/i.test(name || "") ? "xl" : "one";

  function addCss() {
    if (document.getElementById("afp-css")) return;
    const st = document.createElement("style");
    st.id = "afp-css"; st.textContent = CSS;
    document.head.appendChild(st);
  }

  // Download icon right of the picker: Excel of the chosen file ("" = every file of this page).
  //   const dl = AshFileDownload(pickerHost, v => url);  dl.set(selectedValue)
  const DL = SV + '<path d="M12 4v11m0 0 4.5-4.5M12 15l-4.5-4.5"/><path d="M5 19h14"/></svg>';
  window.AshFileDownload = function (host, makeUrl) {
    addCss();
    const a = document.createElement("a");
    a.className = "afp-dl";
    a.innerHTML = DL;
    host.insertAdjacentElement("afterend", a);
    // "All files" -> disabled (no link), hover says "Choose File"; a file chosen -> download that file
    const set = (v) => {
      if (v) a.href = makeUrl(v); else a.removeAttribute("href");
      a.classList.toggle("off", !v);
      a.setAttribute("aria-disabled", v ? "false" : "true");
      const t = v ? "Download Excel of this file" : "Choose File";
      a.title = t; a.setAttribute("aria-label", t);
    };
    a.addEventListener("click", (e) => { if (a.classList.contains("off")) e.preventDefault(); });
    set("");
    return { set };
  };

  window.AshFilePick = function (host, opt) {
    opt = opt || {};
    addCss();
    const allLabel = opt.all === undefined ? "All files" : opt.all;
    host.classList.add("afp");
    if (opt.align === "right") host.classList.add("right");
    host.innerHTML = `
      <button type="button" class="afp-btn" aria-haspopup="listbox" aria-expanded="false" title="${esc(opt.title || "Show only one uploaded file")}">
        ${FILE}<span class="afp-txt">${esc(allLabel || "Select")}</span>${CHEV}</button>
      <div class="afp-pop" hidden>
        <label class="afp-find">${SEARCH}<input type="text" placeholder="${esc(opt.placeholder || "Search file name or #number")}" autocomplete="off"></label>
        <div class="afp-list" role="listbox"></div>
      </div>`;
    const btn = host.querySelector(".afp-btn"), pop = host.querySelector(".afp-pop"), q = host.querySelector("input"),
          list = host.querySelector(".afp-list"), txt = host.querySelector(".afp-txt");
    let items = [], value = "", sig = "";
    const els = () => [...list.querySelectorAll(".afp-item")];
    const visible = () => els().filter(i => !i.hidden);

    function itemHtml(it, isAll) {
      const d = parse(it.at);
      const kind = it.kind || (isAll ? "all" : kindOf(it.name));
      const ic = kind === "xl" ? "XLS" : kind === "one" ? "1" : kind === "auto" ? AUTO : FILE;
      const sub = it.sub != null ? it.sub : [d ? timeTxt(d) : "", it.extra || ""].filter(Boolean).join(" · ");
      return `<button type="button" class="afp-item${it.top || isAll ? " afp-top" : ""}${it.held ? " held" : ""}" role="option" data-v="${esc(it.v)}"
          data-day="${d ? dk(d) : ""}" data-q="${esc(((it.name || "") + " " + (it.badge || "") + " " + (it.search || "")).toLowerCase())}">
        <span class="afp-ic ${kind}">${ic}</span>
        <span class="afp-main"><b>${esc(it.name)}</b>${sub ? `<small>${esc(sub)}</small>` : ""}</span>
        ${it.badge ? `<span class="afp-id">${esc(it.badge)}</span>` : ""}</button>`;
    }
    function build() {
      let html = "";
      if (allLabel) html += itemHtml({ v: "", name: allLabel, sub: items.filter(i => !i.top).length + " file" + (items.filter(i => !i.top).length === 1 ? "" : "s") }, true);
      items.filter(i => i.top).forEach(i => { html += itemHtml(i); });
      let last = null;
      items.filter(i => !i.top).forEach(i => {
        const d = parse(i.at), key = d ? dk(d) : "";
        if (key !== last) { html += `<div class="afp-day" data-day="${key}">${d ? dayLabel(d) : "Other"}</div>`; last = key; }
        html += itemHtml(i);
      });
      html += `<div class="afp-none" hidden>${items.length ? "No file matches" : "No files yet"}</div>`;
      list.innerHTML = html;
      els().forEach(el => el.addEventListener("click", () => pick(el.dataset.v)));
      filter(); paint();
    }
    function paint() {
      els().forEach(el => { const on = el.dataset.v === value; el.classList.toggle("on", on); el.setAttribute("aria-selected", on); });
      const cur = items.find(i => String(i.v) === value);
      txt.textContent = cur ? cur.name + (cur.badge ? "  " + cur.badge : "") : (allLabel || "Select");
      btn.classList.toggle("on", !!value && !!allLabel);
    }
    function filter() {
      const s = q.value.trim().toLowerCase();
      els().forEach(el => { el.hidden = !!s && !el.dataset.q.includes(s); });
      list.querySelectorAll(".afp-day").forEach(h => {
        h.hidden = !els().some(el => !el.hidden && el.dataset.day === h.dataset.day && !el.classList.contains("afp-top"));
      });
      list.querySelector(".afp-none").hidden = visible().length > 0;
    }
    function open() {
      pop.hidden = false; btn.setAttribute("aria-expanded", "true"); q.value = ""; filter();
      const cur = list.querySelector(".afp-item.on"); if (cur) cur.scrollIntoView({ block: "nearest" });
      setTimeout(() => {
        q.focus({ preventScroll: true });
        const r = pop.getBoundingClientRect();
        if (r.bottom > innerHeight) pop.scrollIntoView({ block: "end", behavior: "smooth" });
      }, 0);
    }
    function close(focus) { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); if (focus) btn.focus(); }
    function pick(v) {
      close(true);
      if (v === value) return;
      value = v; paint();
      if (opt.onChange) opt.onChange(v);
    }
    btn.addEventListener("click", () => pop.hidden ? open() : close());
    q.addEventListener("input", filter);
    pop.addEventListener("keydown", e => {
      const vis = visible(), at = vis.indexOf(document.activeElement);
      if (e.key === "ArrowDown") { e.preventDefault(); (vis[at + 1] || vis[0] || q).focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); (at > 0 ? vis[at - 1] : q).focus(); }
      else if (e.key === "Enter" && document.activeElement === q && vis.length) { e.preventDefault(); pick(vis[0].dataset.v); }
      else if (e.key === "Escape") { e.preventDefault(); close(true); }
    });
    document.addEventListener("click", e => { if (!pop.hidden && !e.composedPath().includes(host)) close(); });

    return {
      get value() { return value; },
      setValue(v) { value = v == null ? "" : String(v); paint(); },
      set(next) {
        next = (next || []).map(i => Object.assign({}, i, { v: String(i.v) }));
        const s = JSON.stringify(next);
        if (s === sig) return;            // nothing changed (pages refresh every few seconds)
        sig = s; items = next;
        if (value && !items.some(i => i.v === value) && allLabel) { value = ""; if (opt.onChange) opt.onChange(""); }
        if (pop.hidden) build(); else { const keep = q.value; build(); q.value = keep; filter(); }
      },
    };
  };
})();
