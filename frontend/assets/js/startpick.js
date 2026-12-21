/* Start on / Download on picker (Settings: Automatic Time Setup + Clients Set Time).
   Markup:
     <div class="spk" data-spk data-empty="Start now">
       <input type="hidden" name="checkin.start_at" value="2026-12-05T10:00">
       <button type="button" class="spk-btn">..</button><button type="button" class="spk-x">..</button>
     </div>
   Value = "YYYY-MM-DDTHH:MM" (kaali = udane). Picker: left calendar, right time (hour / minute / AM-PM), Clear / Set.
   Web Checkin / Boarding Pass upload popup-la irukkura adhe design. */
(function () {
  if (window.AshStartPick) return;
  const pad = (n) => String(n).padStart(2, "0");
  const MON = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const CAL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
  const X = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>';
  const UP = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m18 15-6-6-6 6"/></svg>';
  const DN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
  const SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">';

  const css = document.createElement("style");
  css.textContent = `
  .spk { position: relative; display: flex; align-items: center; height: 42px; width: 250px; max-width: 100%; border: 1.5px solid var(--line-strong, #d3d8e6);
         border-radius: 12px; background: var(--card, #fff); transition: .15s ease; }
  .spk:hover, .spk:focus-within { border-color: var(--accent, #3b6fb6); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .12); }
  .spk-btn { flex: 1; min-width: 0; height: 100%; display: flex; align-items: center; gap: 9px; padding: 0 12px; border: 0; background: none;
             cursor: pointer; font: 700 .88rem var(--font, inherit); color: var(--text-2, #334155); text-align: left; }
  .spk-btn .ic { width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; flex: none;
                 background: var(--accent-soft, #e9f2fb); color: var(--accent, #3b6fb6); }
  .spk-btn .ic svg { width: 15px; height: 15px; }
  .spk-txt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .spk.set { border-color: var(--accent, #3b6fb6); background: var(--accent-soft, #e9f2fb); }
  .spk.set .spk-btn { color: var(--accent, #3b6fb6); font-weight: 800; }
  .spk.set .spk-btn .ic { background: var(--accent, #3b6fb6); color: #fff; }
  .spk.past { border-color: var(--line-strong, #d3d8e6); background: var(--soft, #f8f9fd); }
  .spk.past .spk-btn { color: var(--muted, #64748b); text-decoration: line-through; }
  .spk-x { width: 30px; height: 30px; margin-right: 5px; border: 0; border-radius: 8px; background: none; cursor: pointer; flex: none;
           color: var(--muted, #64748b); display: grid; place-items: center; }
  .spk-x:hover { background: #fff1f3; color: #be123c; }
  .spk-x svg { width: 14px; height: 14px; }
  .spk-x[hidden] { display: none; }
  .spk.ro { border-color: transparent; background: var(--soft, #f8f9fd); box-shadow: none; }
  .spk.ro .spk-btn { cursor: default; }
  .spk.ro .spk-x { display: none; }

  .spk-pop { position: fixed; z-index: 2000; width: 530px; max-width: calc(100vw - 16px); display: grid; grid-template-columns: minmax(0, 1fr) 204px;
             background: var(--card, #fff); border: 1px solid var(--line, #e5e8f1); border-radius: 18px; overflow: hidden; font-family: var(--font, inherit);
             box-shadow: 0 24px 60px rgba(15, 23, 42, .22), 0 2px 6px rgba(15, 23, 42, .08); }
  .spk-pop[hidden] { display: none; }
  .spk-cal { padding: 14px 14px 10px; }
  .spk-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
  .spk-head b { font-size: .95rem; font-weight: 800; color: var(--text, #0f172a); }
  .spk-nav { width: 32px; height: 32px; border-radius: 9px; border: 1px solid var(--line, #e5e8f1); background: var(--card, #fff); color: var(--text-2, #334155);
             font: 700 1.2rem/1 var(--font, inherit); cursor: pointer; display: grid; place-items: center; padding-bottom: 3px; }
  .spk-nav:hover:not(:disabled) { border-color: var(--accent, #3b6fb6); color: var(--accent, #3b6fb6); }
  .spk-nav:disabled { opacity: .35; cursor: default; }
  .spk-week, .spk-days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); }
  .spk-week span { text-align: center; font-size: .64rem; font-weight: 800; color: var(--muted, #64748b); text-transform: uppercase; padding: 4px 0 6px; }
  .spk-days { row-gap: 3px; }
  .spk-d { height: 34px; border: 0; background: none; border-radius: 10px; cursor: pointer; font: 700 .82rem var(--font, inherit); color: var(--text, #0f172a); }
  .spk-d:hover:not(:disabled) { background: var(--soft, #f8f9fd); box-shadow: inset 0 0 0 1px var(--line-strong, #d3d8e6); }
  .spk-d.out { color: #94a3b8; }
  .spk-d:disabled { color: #cbd5e1; cursor: default; }
  .spk-d.now { box-shadow: inset 0 0 0 2px var(--accent, #3b6fb6); color: var(--accent, #3b6fb6); }
  .spk-d.on { background: var(--accent, #3b6fb6); color: #fff; box-shadow: 0 4px 10px rgba(var(--b1rgb, 59, 111, 182), .3); }
  .spk-d.now:hover:not(:disabled) { color: var(--accent, #3b6fb6); box-shadow: inset 0 0 0 2px var(--accent, #3b6fb6); }   /* hover-laiyum today number theriyanum */
  .spk-d.on:hover:not(:disabled) { background: var(--accent, #3b6fb6); color: #fff; filter: brightness(1.08);
                                   box-shadow: 0 4px 10px rgba(var(--b1rgb, 59, 111, 182), .3); }   /* select aana date: hover-la blue + white thaan */
  .spk-time { display: flex; flex-direction: column; gap: 12px; padding: 14px 12px; background: var(--soft, #f8f9fd); border-left: 1px solid var(--line, #e5e8f1); }
  .spk-tl { display: flex; align-items: center; gap: 6px; font-size: .68rem; font-weight: 800; color: var(--muted, #64748b); text-transform: uppercase; letter-spacing: .08em; }
  .spk-tl svg { width: 13px; height: 13px; }
  /* Time: normal white card - Hour / Minute type pannalaam (▲▼-um), AM / PM */
  .spk-pop .spk-face { display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 14px 10px; border-radius: 14px;
             background: var(--card, #fff); border: 1px solid var(--line, #e5e8f1); box-shadow: 0 1px 3px rgba(15, 23, 42, .05); }
  .spk-pop .spk-clock { display: flex; align-items: center; gap: 6px; }
  .spk-pop .spk-col { display: flex; flex-direction: column; align-items: center; gap: 2px; }
  .spk-pop .spk-col button { width: 36px; height: 20px; border: 0; border-radius: 6px; background: none; color: var(--muted, #64748b); cursor: pointer;
                    display: grid; place-items: center; padding: 0; }
  .spk-pop .spk-col button:hover { background: var(--soft, #f8f9fd); color: var(--accent, #3b6fb6); }
  .spk-pop .spk-col button svg { width: 15px; height: 15px; }
  .spk-pop .spk-col input { width: 52px; height: 44px; box-sizing: border-box; margin: 0; padding: 0; text-align: center; border-radius: 10px;
                   border: 1.5px solid var(--line-strong, #d3d8e6); background: var(--card, #fff); color: var(--text, #0f172a); outline: none;
                   font: 800 1.3rem var(--font, inherit); font-variant-numeric: tabular-nums; transition: .12s ease; }
  .spk-pop .spk-col input:focus { border-color: var(--accent, #3b6fb6); box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .14); }
  .spk-pop .spk-colon { font-size: 1.3rem; font-weight: 800; color: var(--muted, #64748b); padding-bottom: 2px; }
  .spk-pop .spk-ampm { display: inline-flex; padding: 3px; gap: 3px; border-radius: 10px; background: var(--soft, #f8f9fd); border: 1px solid var(--line, #e5e8f1); }
  .spk-pop .spk-ampm button { border: 0; background: none; padding: 6px 16px; border-radius: 8px; cursor: pointer; font: 800 .8rem var(--font, inherit);
                     color: var(--text-2, #334155); }
  .spk-pop .spk-ampm button.on { background: var(--accent, #3b6fb6); color: #fff; box-shadow: 0 2px 6px rgba(var(--b1rgb, 59, 111, 182), .3); }
  /* Current date & time: soft blue pill (icon circle); select aanaa gradient */
  .spk-pop .spk-now { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 46px; box-sizing: border-box; margin: 0; padding: 7px 12px 7px 7px;
             border-radius: 13px; cursor: pointer; text-align: left; border: 1px solid var(--c-c7d2fe, var(--b1s2, #c6def3));
             background: var(--accent-soft, #e9f2fb); color: var(--accent, #3b6fb6); font: 800 .8rem/1.2 var(--font, inherit);
             transition: .15s ease; outline: none; }
  .spk-pop .spk-now .ni { width: 32px; height: 32px; border-radius: 10px; display: grid; place-items: center; flex: none; background: var(--card, #fff);
                 color: var(--accent, #3b6fb6); box-shadow: 0 1px 3px rgba(15, 23, 42, .1); }
  .spk-pop .spk-now .ni svg { width: 17px; height: 17px; }
  .spk-pop .spk-now small { display: block; margin-top: 1px; font-size: .68rem; font-weight: 700; opacity: .75; }
  .spk-pop .spk-now:hover { transform: translateY(-1px); box-shadow: 0 6px 14px rgba(var(--b1rgb, 59, 111, 182), .18); }
  .spk-pop .spk-now:focus-visible { box-shadow: 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .25); }
  .spk-pop .spk-now.on { border-color: transparent; color: #fff; background: var(--grad, linear-gradient(135deg, #4f3c99, #3e87c7 50%, #18bcd4));
                box-shadow: 0 8px 18px rgba(var(--b1rgb, 59, 111, 182), .3); }
  .spk-pop .spk-now.on .ni { background: rgba(255, 255, 255, .2); color: #fff; box-shadow: none; }
  /* Time pattern: Hour : Minute + AM / PM ore row-la; digits keezha HR / MIN (colours maaradhu) */
  .spk-pop .spk-face { flex-direction: row; justify-content: center; align-items: center; gap: 10px; padding: 12px 10px; }
  .spk-pop .spk-clock { gap: 4px; }
  .spk-pop .spk-col::after { content: attr(data-l); margin-top: 1px; font-size: .58rem; font-weight: 800; letter-spacing: .1em; color: var(--muted, #64748b); }
  .spk-pop .spk-col button { width: 30px; height: 18px; }
  .spk-pop .spk-col input { width: 46px; height: 46px; border: 0; border-radius: 12px; background: var(--soft, #f8f9fd); font-size: 1.45rem; }
  .spk-pop .spk-col input:focus { background: var(--card, #fff); box-shadow: inset 0 0 0 2px var(--accent, #3b6fb6), 0 0 0 3px rgba(var(--b1rgb, 59, 111, 182), .12); }
  .spk-pop .spk-colon { padding-bottom: 14px; }
  .spk-pop .spk-ampm { flex-direction: column; }
  .spk-pop .spk-ampm button { padding: 8px 10px; font-size: .74rem; }
  /* Current date & time: ore line */
  .spk-pop .spk-now { justify-content: center; gap: 8px; min-height: 42px; padding: 6px 10px 6px 6px; white-space: nowrap; font-size: .78rem; }
  .spk-pop .spk-now .ni { width: 28px; height: 28px; border-radius: 9px; }
  .spk-pop .spk-now .ni svg { width: 15px; height: 15px; }
  /* Gradient border-kku keezha repeat aagaama (ending-la dark line illa) - Records button maadhiri smooth */
  .spk-pop .spk-now.on { border: 0; padding: 7px 11px 7px 7px; background-origin: border-box; background-repeat: no-repeat; }
  .spk-foot { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; padding: 11px 14px; border-top: 1px solid var(--line, #e5e8f1); background: #fbfbfe; }
  .spk-sum { flex: 1; min-width: 0; font-size: .8rem; font-weight: 700; color: var(--text-2, #334155); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .spk-sum.err { color: #be123c; white-space: normal; }
  .spk-foot button { border: 0; border-radius: 10px; padding: 8px 16px; cursor: pointer; font: 800 .84rem var(--font, inherit); }
  .spk-clear { background: var(--card, #fff); color: var(--text-2, #334155); box-shadow: inset 0 0 0 1px var(--line-strong, #d3d8e6); }
  .spk-set { color: #fff; background: var(--grad, var(--accent, #3b6fb6)); }
  @media (max-width: 560px) { .spk-pop { grid-template-columns: minmax(0, 1fr); } .spk-time { border-left: 0; border-top: 1px solid var(--line, #e5e8f1); } .spk { min-width: 0; } }
  `;
  document.head.appendChild(css);

  const iso = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const parse = (v) => { const d = v ? new Date(String(v).slice(0, 16)) : null; return d && isFinite(d) ? d : null; };
  const fmt = (d, wd) => d.toLocaleString("en-IN", Object.assign(wd ? { weekday: "short" } : {},
    { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true })).replace(" am", " AM").replace(" pm", " PM");
  const when = (x) => { const [y, m, d] = x.d.split("-").map(Number); return new Date(y, m - 1, d, (x.h % 12) + (x.pm ? 12 : 0), x.m); };

  function paint(box) {
    const inp = box.querySelector("input"), v = parse(inp && inp.value);
    const d = v && v.getTime() > Date.now() + 60e3 ? v : null;   // current / mudinja = kaali (udane)
    const past = false;
    if (!box.querySelector(".spk-btn")) {
      box.insertAdjacentHTML("beforeend", `<button type="button" class="spk-btn"><span class="ic">${CAL}</span><span class="spk-txt"></span></button>
        <button type="button" class="spk-x" title="Clear" aria-label="Clear">${X}</button>`);
    }
    box.classList.toggle("set", !!d && !past);
    box.classList.toggle("past", past);
    const empty = "Current Date & Time";   // kaali / current = udane
    box.querySelector(".spk-txt").textContent = d ? fmt(d) : empty;
    box.querySelector(".spk-x").hidden = !d;
    box.querySelector(".spk-btn").disabled = box.classList.contains("ro");
  }
  function paintAll(root) { (root || document).querySelectorAll("[data-spk]").forEach(paint); }

  let pop = null, cur = null, view = null, D = null;
  function build() {
    if (pop) return;
    pop = document.createElement("div");
    pop.className = "spk-pop"; pop.hidden = true; pop.setAttribute("role", "dialog"); pop.setAttribute("aria-label", "Choose date and time");
    pop.innerHTML = `<div class="spk-cal">
        <div class="spk-head"><button type="button" class="spk-nav" data-a="prev" aria-label="Previous month">‹</button><b class="spk-month"></b>
          <button type="button" class="spk-nav" data-a="next" aria-label="Next month">›</button></div>
        <div class="spk-week"><span>Mo</span><span>Tu</span><span>We</span><span>Th</span><span>Fr</span><span>Sa</span><span>Su</span></div>
        <div class="spk-days"></div></div>
      <div class="spk-time"><div class="spk-tl">${SV}<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>Time</div>
        <div class="spk-face"><div class="spk-clock">
          <div class="spk-col" data-l="HR"><button type="button" data-a="h+" aria-label="Hour up">${UP}</button><input class="spk-h" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="Hour"><button type="button" data-a="h-" aria-label="Hour down">${DN}</button></div>
          <span class="spk-colon">:</span>
          <div class="spk-col" data-l="MIN"><button type="button" data-a="m+" aria-label="Minute up">${UP}</button><input class="spk-m" inputmode="numeric" maxlength="2" autocomplete="off" aria-label="Minute"><button type="button" data-a="m-" aria-label="Minute down">${DN}</button></div>
        </div><div class="spk-ampm"><button type="button" data-a="am">AM</button><button type="button" data-a="pm">PM</button></div></div>
        <button type="button" class="spk-now" data-a="now" title="Runs as soon as you upload"><span class="ni"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span><span>Current date &amp; time</span></button></div>
      <div class="spk-foot"><span class="spk-sum"></span><button type="button" class="spk-clear" data-a="clear">Clear</button>
        <button type="button" class="spk-set" data-a="set">Set</button></div>`;
    document.body.appendChild(pop);
    pop.addEventListener("input", (e) => {   // Hour / Minute type pannalaam
      const el = e.target;
      if (!el.matches(".spk-h, .spk-m")) return;
      el.value = el.value.replace(/[^0-9]/g, "").slice(0, 2);
      const n = parseInt(el.value, 10);
      if (el.matches(".spk-h") && n >= 1 && n <= 12) D.h = n;
      if (el.matches(".spk-m") && n >= 0 && n <= 59) D.m = n;
      draw();
    });
    pop.addEventListener("focusout", (e) => { if (e.target.matches(".spk-h, .spk-m")) setTimeout(() => draw(), 0); });
    pop.addEventListener("click", onClick);
    pop.addEventListener("wheel", (e) => {
      const col = e.target.closest(".spk-col");
      if (!col) return;
      e.preventDefault();
      const up = e.deltaY < 0;
      if (col.querySelector('[data-a="h+"]')) D.h = up ? D.h % 12 + 1 : (D.h + 10) % 12 + 1;
      else D.m = up ? (D.m + 5) % 60 : (D.m + 55) % 60;
      draw();
    }, { passive: false });
  }
  function draw(err) {
    const q = (s) => pop.querySelector(s), y = view.getFullYear(), m = view.getMonth(), t = new Date(), today = iso(t);
    q(".spk-month").textContent = MON[m] + " " + y;
    q('[data-a="prev"]').disabled = y < t.getFullYear() || (y === t.getFullYear() && m <= t.getMonth());
    const start = new Date(y, m, 1 - ((new Date(y, m, 1).getDay() + 6) % 7));
    let html = "";
    for (let i = 0; i < 42; i++) {
      const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), v = iso(day);
      const c = ["spk-d"];
      if (day.getMonth() !== m) c.push("out");
      if (v === today) c.push("now");
      if (v === D.d) c.push("on");
      html += `<button type="button" class="${c.join(" ")}" data-d="${v}"${v < today ? " disabled" : ""}>${day.getDate()}</button>`;
    }
    q(".spk-days").innerHTML = html;
    [["h", D.h], ["m", D.m]].forEach(([u, n]) => { const el = q(".spk-" + u); if (document.activeElement !== el) el.value = pad(n); });
    pop.querySelectorAll(".spk-ampm button").forEach((b) => b.classList.toggle("on", (b.dataset.a === "pm") === D.pm));
    const n = new Date(), nh = n.getHours();   // Current date & time button highlight
    pop.querySelector(".spk-now").classList.toggle("on", D.d === iso(n) && D.h === (nh % 12 || 12) && D.m === n.getMinutes() && D.pm === nh >= 12);
    const sum = q(".spk-sum");
    sum.classList.toggle("err", !!err);
    const w = when(D);
    sum.textContent = err || (w.getTime() <= Date.now() + 60e3 ? "Current time"
      : (cur && cur.dataset.empty === "After check-in" ? "Download " : "Starts ") + fmt(w, true));
  }
  function place() {
    if (!pop || pop.hidden || !cur) return;
    const r = cur.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, vw = innerWidth, vh = innerHeight;
    let top = r.bottom + 8;
    if (top + h > vh - 8 && r.top - h - 8 >= 8) top = r.top - h - 8;
    pop.style.top = Math.max(8, Math.min(top, vh - h - 8)) + "px";
    pop.style.left = Math.max(8, Math.min(r.left, vw - w - 8)) + "px";
  }
  function open(box) {
    build();
    cur = box;
    const v = parse(box.querySelector("input").value);
    const base = v && v.getTime() > Date.now() ? v : new Date();   // illana current date & time
    const H = base.getHours();
    D = { d: iso(base), h: H % 12 || 12, m: base.getMinutes(), pm: H >= 12 };
    view = new Date(base.getFullYear(), base.getMonth(), 1);
    pop.hidden = false;
    draw(); place();
  }
  function close() { if (pop) pop.hidden = true; cur = null; }
  function setValue(box, v) {
    const inp = box.querySelector("input");
    inp.value = v;
    paint(box);
    inp.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function onClick(e) {
    const b = e.target.closest("button");
    if (!b || !cur) return;
    const a = b.dataset.a;
    if (b.dataset.d) D.d = b.dataset.d;
    else if (a === "prev" || a === "next") view = new Date(view.getFullYear(), view.getMonth() + (a === "next" ? 1 : -1), 1);
    else if (a === "h+") D.h = D.h % 12 + 1;
    else if (a === "h-") D.h = (D.h + 10) % 12 + 1;
    else if (a === "m+") D.m = (D.m + 5) % 60;
    else if (a === "m-") D.m = (D.m + 55) % 60;
    else if (a === "am" || a === "pm") D.pm = a === "pm";
    else if (a === "now") { const n = new Date(), H = n.getHours(); D = { d: iso(n), h: H % 12 || 12, m: n.getMinutes(), pm: H >= 12 }; view = new Date(n.getFullYear(), n.getMonth(), 1); }
    else if (a === "clear") { const box = cur; close(); setValue(box, ""); return; }
    else if (a === "set") {
      const dt = when(D);
      const box = cur; close();   // current (illa munnaadi) time = kaali = upload pannina udane
      setValue(box, dt.getTime() <= Date.now() + 60e3 ? "" : `${D.d}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`);
      box.querySelector(".spk-btn").focus();
      return;
    }
    draw();
  }
  document.addEventListener("click", (e) => {
    const box = e.target.closest("[data-spk]");
    if (!box || box.classList.contains("ro")) return;
    if (e.target.closest(".spk-x")) { close(); setValue(box, ""); return; }
    if (e.target.closest(".spk-btn")) { const same = pop && !pop.hidden && cur === box; close(); if (!same) open(box); }
  });
  document.addEventListener("mousedown", (e) => {
    if (pop && !pop.hidden && !pop.contains(e.target) && !e.target.closest("[data-spk]")) close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pop && !pop.hidden) { e.stopImmediatePropagation(); const b = cur; close(); if (b) b.querySelector(".spk-btn").focus(); }
  }, true);
  setInterval(() => paintAll(), 30000);   // "Now · <current time>" live-aa
  addEventListener("resize", place);
  addEventListener("scroll", place, true);
  // Settings page JS-la pinnaadi draw aagum: pudhu [data-spk] vandhaa thaane paint
  new MutationObserver((list) => {
    for (const m of list) for (const n of m.addedNodes) {
      if (n.nodeType !== 1) continue;
      if (n.matches && n.matches("[data-spk]")) paint(n);
      if (n.querySelectorAll) n.querySelectorAll("[data-spk]").forEach(paint);
    }
  }).observe(document.documentElement, { childList: true, subtree: true });
  if (document.readyState !== "loading") paintAll(); else document.addEventListener("DOMContentLoaded", () => paintAll());

  window.AshStartPick = { paint, paintAll, close };
})();
