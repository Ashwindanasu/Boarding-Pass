/* Settings > Client > Access: a client may get "Only Bulk Upload" or "Only Single Upload" per page.
 * This hides the other tab on Web Checkin / Boarding Pass / WhatsApp Sender / Flown and opens the allowed one.
 * (The backend also refuses the other upload, so this is only the look.) TeSePr logins -> Both, nothing changes. */
(function () {
  var p = location.pathname;
  var page = /\/checkin(\.html)?$/.test(p) ? "checkin" : /\/boarding-pass(\.html)?$/.test(p) ? "bp"
           : /\/whatsapp\/send-message(\.html)?$/.test(p) ? "whatsapp" : /\/flown(\.html)?$/.test(p) ? "flown" : "";
  if (!page) return;
  var TAB = { checkin: ".modes a[data-mode]", bp: ".modes a[data-mode]", whatsapp: ".sm-modes [data-sm]", flown: "#upTabs [data-up]" }[page];
  var modeOf = function (el) { return el.dataset.mode || el.dataset.sm || el.dataset.up; };

  function apply(allowed) {
    if (allowed !== "bulk" && allowed !== "single") return;
    var tabs = Array.prototype.slice.call(document.querySelectorAll(TAB));
    var keep = tabs.filter(function (t) { return modeOf(t) === allowed; })[0];
    if (!keep) return;
    tabs.forEach(function (t) { if (t !== keep) t.hidden = true; t.style.display = t === keep ? "" : "none"; });
    var bar = keep.parentElement;
    bar.classList.add("acc-one");   // only one tab: full width, not a switch
    if (!keep.classList.contains("on")) keep.click();
    // page code may switch back later (e.g. a folder button opens Bulk): keep the allowed one open
    new MutationObserver(function () { if (!keep.classList.contains("on")) keep.click(); })
      .observe(bar, { subtree: true, attributes: true, attributeFilter: ["class"] });
  }

  var css = document.createElement("style");
  css.textContent = ".acc-one { grid-template-columns: 1fr !important; } .acc-one > * { flex: 1 1 100% !important; cursor: default; }";
  document.head.appendChild(css);

  function go() {
    fetch("/@api/auth/me", { cache: "no-store" }).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j && j.access) apply(j.access[page]); }).catch(function () {});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", go); else go();
})();
