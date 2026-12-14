// TeSePr date + time picker (History page From / To).
// <input data-dtp id="range-from"> stays the real value holder ("YYYY-MM-DDTHH:MM", same as datetime-local),
// so history.js keeps reading / writing .value as before. A styled button shows the value and opens the picker.
(function () {
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const SHORT = MONTHS.map(m => m.slice(0, 3));
  const pad = n => String(n).padStart(2, "0");
  const parse = v => { const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(v || ""); return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5]) : null; };
  const fmt = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const show = d => { const h = d.getHours() % 12 || 12; return `${pad(d.getDate())} ${SHORT[d.getMonth()]} ${d.getFullYear()}, ${pad(h)}:${pad(d.getMinutes())} ${d.getHours() < 12 ? "AM" : "PM"}`; };
  const CAL = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
  let open = null;   // {input, pop}

  function close() { if (open) { open.pop.remove(); open.btn.classList.remove("on"); open = null; } }
  document.addEventListener("mousedown", e => { if (open && !open.pop.contains(e.target) && !open.btn.contains(e.target)) close(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") close(); });

  function enhance(input) {
    const proto = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value");
    input.type = "hidden";
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "dtp-btn";
    input.after(btn);
    const refresh = () => { const d = parse(proto.get.call(input)); btn.innerHTML = `<span>${d ? show(d) : "Any time"}</span>`; btn.classList.toggle("empty", !d); };
    Object.defineProperty(input, "value", { get() { return proto.get.call(input); }, set(v) { proto.set.call(input, v); refresh(); } });
    refresh();
    btn.addEventListener("click", () => { if (open && open.input === input) return close(); close(); openPicker(input, btn); });
  }

  function openPicker(input, btn) {
    const cur = parse(input.value) || new Date(new Date().setSeconds(0, 0));
    let view = new Date(cur.getFullYear(), cur.getMonth(), 1);
    let sel = new Date(cur);
    const pop = document.createElement("div");
    pop.className = "dtp-pop";
    btn.parentElement.style.position = "relative";
    btn.after(pop);
    btn.classList.add("on");
    open = { input, btn, pop };

    function render() {
      const first = (new Date(view.getFullYear(), view.getMonth(), 1).getDay() + 6) % 7;   // Monday first
      const days = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate();
      const today = new Date();
      let cells = "";
      for (let i = 0; i < first; i++) cells += "<span></span>";
      for (let d = 1; d <= days; d++) {
        const isSel = sel.getFullYear() === view.getFullYear() && sel.getMonth() === view.getMonth() && sel.getDate() === d;
        const isToday = today.getFullYear() === view.getFullYear() && today.getMonth() === view.getMonth() && today.getDate() === d;
        cells += `<button type="button" class="dtp-d${isSel ? " sel" : ""}${isToday ? " today" : ""}" data-d="${d}">${d}</button>`;
      }
      const h12 = sel.getHours() % 12 || 12, pm = sel.getHours() >= 12;
      pop.innerHTML = `
        <div class="dtp-head">
          <button type="button" class="dtp-nav" data-m="-1" aria-label="Previous month">‹</button>
          <b>${MONTHS[view.getMonth()]} ${view.getFullYear()}</b>
          <button type="button" class="dtp-nav" data-m="1" aria-label="Next month">›</button>
        </div>
        <div class="dtp-week">${["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].map(w => `<span>${w}</span>`).join("")}</div>
        <div class="dtp-days">${cells}</div>
        <div class="dtp-time">
          <span class="dtp-tl">Time</span>
          <select class="dtp-h" aria-label="Hour">${Array.from({ length: 12 }, (_, i) => i + 1).map(h => `<option${h === h12 ? " selected" : ""}>${pad(h)}</option>`).join("")}</select>
          <b>:</b>
          <select class="dtp-m" aria-label="Minute">${Array.from({ length: 60 }, (_, i) => i).map(m => `<option${m === sel.getMinutes() ? " selected" : ""}>${pad(m)}</option>`).join("")}</select>
          <div class="dtp-ap"><button type="button" data-ap="am" class="${pm ? "" : "on"}">AM</button><button type="button" data-ap="pm" class="${pm ? "on" : ""}">PM</button></div>
        </div>
        <div class="dtp-foot">
          <button type="button" class="dtp-link" data-act="now">Now</button>
          <button type="button" class="dtp-done" data-act="done">Done</button>
        </div>`;
    }
    function setTime() {
      const h = +pop.querySelector(".dtp-h").value % 12, m = +pop.querySelector(".dtp-m").value;
      const pm = pop.querySelector(".dtp-ap .on").dataset.ap === "pm";
      sel.setHours(h + (pm ? 12 : 0), m, 0, 0);
    }
    pop.addEventListener("click", e => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.dataset.m) { view = new Date(view.getFullYear(), view.getMonth() + +t.dataset.m, 1); setTime(); render(); }
      else if (t.dataset.d) { setTime(); sel = new Date(view.getFullYear(), view.getMonth(), +t.dataset.d, sel.getHours(), sel.getMinutes()); render(); }
      else if (t.dataset.ap) { pop.querySelectorAll(".dtp-ap button").forEach(b => b.classList.toggle("on", b === t)); setTime(); }
      else if (t.dataset.act === "now") { sel = new Date(new Date().setSeconds(0, 0)); view = new Date(sel.getFullYear(), sel.getMonth(), 1); render(); }
      else if (t.dataset.act === "done") { setTime(); input.value = fmt(sel); close(); }
    });
    pop.addEventListener("change", setTime);
    render();
  }

  document.querySelectorAll("input[data-dtp]").forEach(enhance);
})();
