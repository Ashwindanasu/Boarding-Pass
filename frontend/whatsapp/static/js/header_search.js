// WhatsApp Sender header search (PNR / name / phone / file).
// Search button is disabled while the box is empty. Works on the open view:
// Automatic queue, Send Message (boarding pass list), History, Dashboard (recent messages).
(function () {
  const f = document.getElementById("waSearch");
  if (!f) return;
  const inp = f.querySelector("input"), btn = f.querySelector(".qs-btn"), x = f.querySelector(".qs-x");
  window.WA_SEARCH = "";

  function feed(id, v) {   // page-oda sondha search box-ku anuppum (adhu hide aagi irukkum)
    const el = document.getElementById(id);
    if (!el) return false;
    el.value = v;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    return true;
  }
  function apply(v) {
    window.WA_SEARCH = v;
    document.dispatchEvent(new CustomEvent("wa-search", { detail: v }));   // Automatic queue
    feed("history-search", v);
    feed("bp-search", v);
    const body = document.getElementById("recent-body");                   // Dashboard
    if (body) {
      const t = v.toLowerCase();
      body.querySelectorAll("tr").forEach((tr) => { tr.style.display = !t || tr.textContent.toLowerCase().includes(t) ? "" : "none"; });
    }
  }
  const sync = () => { btn.disabled = !inp.value.trim(); x.hidden = !inp.value; };
  inp.addEventListener("input", () => { sync(); if (!inp.value.trim() && window.WA_SEARCH) apply(""); });
  f.addEventListener("submit", (e) => { e.preventDefault(); const v = inp.value.trim(); if (v) apply(v); });
  x.addEventListener("click", () => { inp.value = ""; sync(); apply(""); inp.focus(); });
  sync();
})();
