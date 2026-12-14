// Shared display helpers (loaded on every page from base.html)

// "919876543211" / "9876543211" / "+91-98765 43211"  ->  "+91 9876543211"
// Display only - the stored/sent number is not changed.
function formatPhone(value) {
  const digits = String(value ?? "").replace(/\D/g, "");
  if (!digits) return "";
  if (digits.length === 10) return "+91 " + digits;
  if (digits.length === 12 && digits.startsWith("91")) return "+91 " + digits.slice(2);
  if (digits.length === 11 && digits.startsWith("0")) return "+91 " + digits.slice(1);
  return "+" + digits; // other countries: just add "+"
}

// ---- Failed -> Retry (WhatsApp thirumba anuppum): <button data-waretry data-pnr=".." data-last="..">
// Backend: WhatsApp app /api/retry (andha passenger-oda kadaisi matched boarding pass-ai adhe number-ku anuppum)
const WA_RETRY_IC = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>';
function waRetryBtn(pnr, last) {
  const e = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  return `<button type="button" class="waretry" data-waretry data-pnr="${e(pnr)}" data-last="${e(last)}" title="Send this WhatsApp again">${WA_RETRY_IC}Retry</button>`;
}
(function () {
  const st = document.createElement("style");
  st.textContent = `
    .waretry { display: inline-flex; align-items: center; gap: 5px; margin: 4px 0 0; padding: 3px 10px; border-radius: 99px; cursor: pointer;
               border: 1px solid var(--c-bfdbfe, #bfdbfe); background: var(--c-eff6ff, #eff6ff); color: var(--c-1d4ed8, #1d4ed8);
               font: 700 .72rem inherit; font-family: inherit; white-space: nowrap; }
    .waretry svg { width: 12px; height: 12px; }
    .waretry:hover:not(:disabled) { background: var(--c-dbeafe, #dbeafe); }
    .waretry:disabled { opacity: .5; cursor: wait; }
    #waAsk { position: fixed; inset: 0; z-index: 2147483000; display: flex; align-items: center; justify-content: center; padding: 16px;
             background: rgba(15, 23, 42, .45); backdrop-filter: blur(3px); }
    #waAsk .bx { width: min(400px, 100%); background: var(--card, #fff); color: var(--text, #0f172a); border-radius: 18px; padding: 24px 22px 18px;
                 text-align: center; box-shadow: 0 24px 60px rgba(15, 23, 42, .3); font-family: inherit; }
    #waAsk .ic { width: 52px; height: 52px; margin: 0 auto 12px; border-radius: 50%; display: grid; place-items: center; color: #1d4ed8; background: #eff6ff; }
    #waAsk .ic svg { width: 22px; height: 22px; }
    #waAsk h3 { margin: 0 0 6px; font-size: 1.08rem; font-weight: 800; }
    #waAsk p { margin: 0 0 18px; color: var(--muted, #64748b); font-size: .88rem; line-height: 1.5; }
    #waAsk .bt { display: flex; gap: 10px; }
    #waAsk button { flex: 1; padding: 10px 14px; border-radius: 11px; font: 700 .9rem inherit; font-family: inherit; cursor: pointer; }
    #waAsk .no { border: 1px solid #cbd5e1; background: #fff; color: #0f172a; }
    #waAsk .yes { border: 0; color: #fff; background: linear-gradient(135deg, var(--b0, #4f3c99), var(--b2, #3e87c7) 50%, var(--b3, #18bcd4)); }
    #waToast { position: fixed; left: 50%; bottom: 26px; transform: translateX(-50%); z-index: 2147483001; padding: 11px 18px; border-radius: 12px;
               color: #fff; font: 700 .86rem inherit; font-family: inherit; box-shadow: 0 12px 30px rgba(15, 23, 42, .25); max-width: 90vw; }`;
  document.head.appendChild(st);
  function toast(msg, ok) {
    const old = document.getElementById("waToast"); if (old) old.remove();
    const t = document.createElement("div"); t.id = "waToast"; t.textContent = msg;
    t.style.background = ok ? "#047857" : "#be123c";
    document.body.appendChild(t); setTimeout(() => t.remove(), 4500);
  }
  function ask(text) {
    return new Promise((res) => {
      const box = document.createElement("div"); box.id = "waAsk";
      box.innerHTML = `<div class="bx"><div class="ic">${WA_RETRY_IC}</div><h3>Send WhatsApp again?</h3><p></p>
        <div class="bt"><button type="button" class="no">Cancel</button><button type="button" class="yes">Confirm</button></div></div>`;
      box.querySelector("p").textContent = text;
      const done = (v) => { box.remove(); document.removeEventListener("keydown", key, true); res(v); };
      const key = (e) => { if (e.key === "Escape") { e.preventDefault(); done(false); } };
      box.querySelector(".no").onclick = () => done(false);
      box.querySelector(".yes").onclick = () => done(true);
      box.addEventListener("click", (e) => { if (e.target === box) done(false); });
      document.addEventListener("keydown", key, true);
      document.body.appendChild(box); box.querySelector(".no").focus();
    });
  }
  document.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-waretry]");
    if (!b || b.disabled) return;
    e.preventDefault(); e.stopPropagation();
    const pnr = b.dataset.pnr, last = b.dataset.last;
    if (!(await ask(`The boarding pass of ${pnr} · ${last} will be sent again on WhatsApp.`))) return;
    b.disabled = true;
    try {
      const r = await fetch("/api/retry", { method: "POST", headers: { "Content-Type": "application/json" },
                                            body: JSON.stringify({ passengers: [{ pnr, last_name: last }] }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Could not send again");
      const ok = (j.success_count || 0) > 0;
      const d = (j.details || [])[0] || {};
      toast(ok ? "WhatsApp sent again" : (d.info || d.status || "WhatsApp send failed again"), ok);
    } catch (err) { toast(err.message || "Server not reachable.", false); }
    finally { b.disabled = false; }
  });
})();
