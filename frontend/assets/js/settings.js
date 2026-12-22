/* TeSePr Settings page (frontend copy of auth.py SETTINGS_PAGE).
 *   settings.html?tab=auto|records|airlines|password|windows|background|whatsapp|theme|internet
 * 1. GET /settings/view?tab=...  (portal app, via ash.js -> backend)  -> page data as JSON
 * 2. /assets/templates/settings.njk (nunjucks = Jinja-like) -> HTML
 * 3. the <script>s inside the template are run again (innerHTML does not run them)
 * Forms (<form method=post action="/settings/...">) are sent with fetch; the JSON reply
 * {ok, tab, messages: [[category, text], ...]} is shown like the old flash messages and the tab is drawn again.
 */
(function () {
  "use strict";
  var TABS = ["clients", "auto", "records", "activity", "password", "windows", "background", "whatsapp", "theme", "internet", "airlines"];
  var root = document.getElementById("ashRoot");

  // Success messages (green .msg.ok) - ella Settings page-layum: page-la kaattaama keezha popup-aa varum,
  // konja neram (3.5 sec) kazhichu thaane pogum (Web Checkin "Uploaded successfully" maadhiri)
  var OK_MS = 3500;
  function okPopup(text) {
    var el = document.getElementById("okPopup");
    if (!el) { el = document.createElement("div"); el.id = "okPopup"; el.setAttribute("role", "status"); el.setAttribute("aria-live", "polite"); document.body.appendChild(el); }
    el.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg><span></span>';
    el.lastChild.textContent = text;
    el.classList.remove("show"); void el.offsetWidth; el.classList.add("show");
    // native timer: page thirumba draw aanaalum (cleanup) indha timer cancel aagaadhu -> popup eppavume pogum
    nativeClearTimeout(el._t); el._t = nativeSetTimeout(function () { el.classList.remove("show"); }, OK_MS);
  }
  window.ashOkPopup = okPopup;
  function okSweep() {
    root.querySelectorAll(".msg.ok").forEach(function (el) {
      if (el.hidden || !el.textContent.trim()) return;
      var text = el.textContent.trim();
      if (el.id) el.hidden = true; else el.remove();   // id irukkura box = hide (thirumba use aagum)
      okPopup(text);
    });
  }
  if (root && window.MutationObserver) {
    new MutationObserver(okSweep).observe(root, { childList: true, subtree: true, characterData: true,
                                                  attributes: true, attributeFilter: ["hidden", "class"] });
  }
  var nativeSetTimeout = window.setTimeout.bind(window), nativeSetInterval = window.setInterval.bind(window);
  var nativeClearTimeout = window.clearTimeout.bind(window), nativeClearInterval = window.clearInterval.bind(window);

  // ------------------------------------------------------------------ nunjucks + Jinja-like filters
  var env = new nunjucks.Environment(null, { autoescape: true });
  var SafeString = nunjucks.runtime.SafeString;
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  var DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var WEEKDAY = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var pad = function (n, w) { n = String(n); while (n.length < (w || 2)) n = "0" + n; return n; };

  // Server sends PC-local times as "2026-11-26T14:05:00" -> formatted as is (no time zone change), like Python strftime
  function strftime(value, fmt) {
    if (value === null || value === undefined || value === "") return "";
    var m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?/.exec(String(value));
    if (!m) return String(value);
    var Y = +m[1], mo = +m[2], d = +m[3], H = +(m[4] || 0), Mi = +(m[5] || 0), S = +(m[6] || 0);
    var wd = new Date(Date.UTC(Y, mo - 1, d)).getUTCDay();
    return String(fmt).replace(/%([a-zA-Z%])/g, function (all, c) {
      switch (c) {
        case "d": return pad(d);
        case "m": return pad(mo);
        case "Y": return String(Y);
        case "y": return pad(Y % 100);
        case "b": return MON[mo - 1];
        case "B": return MONTH[mo - 1];
        case "a": return DAY[wd];
        case "A": return WEEKDAY[wd];
        case "H": return pad(H);
        case "I": return pad(H % 12 || 12);
        case "M": return pad(Mi);
        case "S": return pad(S);
        case "p": return H < 12 ? "AM" : "PM";
        case "%": return "%";
        default: return all;
      }
    });
  }
  env.addFilter("strftime", strftime);
  // Jinja |tojson: HTML-safe JSON (works inside '...' attributes and <script>)
  env.addFilter("tojson", function (v) {
    var s = JSON.stringify(v === undefined ? null : v, function (k, x) { return x instanceof SafeString ? String(x) : x; });
    return nunjucks.runtime.markSafe(s.replace(/</g, "\\u003c").replace(/>/g, "\\u003e")
                                      .replace(/&/g, "\\u0026").replace(/'/g, "\\u0027"));
  });
  // Failed reason: neelamaana / technical error -> chinna simple reason (full text tooltip-la irukkum)
  function reason(t) {
    t = String(t == null ? "" : t).replace(/\s+/g, " ").trim();
    if (!t) return t;
    var m;
    if (/invalid session id|no such window|session deleted|chrome not reachable|disconnected|target window already closed|browser has closed/i.test(t))
      return "Browser closed during the check. Please Retry.";
    if (/timed? ?out|TimeoutException/i.test(t)) return "IndiGo site took too long. Please Retry.";
    if (/net::ERR_|ERR_INTERNET|ERR_NAME_NOT_RESOLVED|Max retries exceeded|Connection (refused|reset|aborted)/i.test(t))
      return "Internet problem. Please Retry.";
    if ((m = /^Wrong PNR '([^']*)'/i.exec(t))) return "Wrong PNR (" + m[1] + ")";
    if (/could not find a booking/i.test(t)) return "PNR or Last Name is wrong";
    if ((m = /Different Airline \(([A-Z0-9]{2})\)/i.exec(t))) return "Different airline (" + m[1] + ")";
    if (/Different Airline/i.test(t)) return "Different airline";
    if (/International Not Available/i.test(t) && (m = /\b([A-Z]{3}(?:-[A-Z]{3})+) is an international/.exec(t))) return "International flight (" + m[1] + ")";
    if (/International Not Available/i.test(t)) return "International flight";
    if (/No 'Download Boarding Pass' link/i.test(t)) return "Boarding pass not ready yet";
    if (/^Message: |Stacktrace|selenium|WebDriver|Exception/i.test(t)) return "Browser error. Please Retry.";
    t = t.split(/(?<=[.!?])\s/)[0];   // mudhal sentence mattum
    return t.length > 80 ? t.slice(0, 77).trim() + "…" : t;
  }
  env.addFilter("reason", reason);
  window.ashReason = reason;
  // Python str.rsplit(sep, maxsplit)
  env.addFilter("rsplit", function (str, sep, max) {
    var parts = String(str).split(sep);
    if (max === undefined || max < 0 || parts.length <= max + 1) return parts;
    var keep = parts.length - max;
    return [parts.slice(0, keep).join(sep)].concat(parts.slice(keep));
  });

  var tplPromise = fetch("/assets/templates/settings.njk?v=93", { cache: "no-cache" })
    .then(function (r) { if (!r.ok) throw new Error("Template not found (" + r.status + ")"); return r.text(); })
    .then(function (src) { return nunjucks.compile(src, env); });

  // ------------------------------------------------------------------ clean-up between draws
  // Template scripts add document/window listeners and timers; they are removed before the next draw.
  var cleanups = [], timers = [];
  window.setTimeout = function () { var id = nativeSetTimeout.apply(null, arguments); timers.push(["t", id]); return id; };
  window.setInterval = function () { var id = nativeSetInterval.apply(null, arguments); timers.push(["i", id]); return id; };
  function cleanup() {
    cleanups.splice(0).forEach(function (fn) { try { fn(); } catch (e) {} });
    timers.splice(0).forEach(function (t) { (t[0] === "t" ? nativeClearTimeout : nativeClearInterval)(t[1]); });
  }
  function runScripts(box) {
    var dAdd = document.addEventListener, wAdd = window.addEventListener;
    document.addEventListener = function (type, fn, opt) {
      cleanups.push(function () { document.removeEventListener(type, fn, opt); });
      return dAdd.call(document, type, fn, opt);
    };
    window.addEventListener = function (type, fn, opt) {
      cleanups.push(function () { window.removeEventListener(type, fn, opt); });
      return wAdd.call(window, type, fn, opt);
    };
    try {
      box.querySelectorAll("script").forEach(function (old) {
        var s = document.createElement("script");
        s.textContent = old.textContent;
        old.replaceWith(s);   // inline script runs now (errors show in the console, the next script still runs)
      });
    } finally {
      document.addEventListener = dAdd;
      window.addEventListener = wAdd;
    }
  }

  // ------------------------------------------------------------------ load + draw
  var ONLY_RECORDS = new URLSearchParams(location.search).get("only") === "records";   // top bar Records button
  function currentTab() {
    if (ONLY_RECORDS) return "records";
    var t = new URLSearchParams(location.search).get("tab") || "clients";
    t = TABS.indexOf(t) >= 0 ? t : "clients";
    return (t === "records" || t === "activity") ? "clients" : t;   // Records thani page (top bar) - Settings-la illa
  }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function showError(text) {
    cleanup();
    root.innerHTML = '<div class="wrap"><header><div><h1>Settings</h1></div></header><div class="msg err">' + esc(text) +
      ' <a href="" style="color:inherit">Try again</a></div></div>';
  }

  var loading = 0;
  function load(tab, messages) {
    var my = ++loading;
    var m = new URLSearchParams(location.search).get("m") || "";
    var url = "/settings/view?tab=" + encodeURIComponent(tab) + (m && tab === "records" ? "&m=" + encodeURIComponent(m) : "");
    return Promise.all([tplPromise, fetch(url, { cache: "no-store" })]).then(function (res) {
      var tpl = res[0], r = res[1];
      if (!r.ok) {
        return r.json().catch(function () { return {}; }).then(function (j) {
          throw new Error(j.error || ("Could not load Settings (HTTP " + r.status + ")."));
        });
      }
      return r.json().then(function (data) {
        if (my !== loading) return;      // a newer tab click won
        draw(tpl, data, messages);
      });
    }).catch(function (e) {
      if (my !== loading) return;
      console.error("Settings load failed", e);
      showError(e.message || "Could not load Settings. Check that TeSePr is running.");
    });
  }

  function draw(tpl, data, messages) {
    if (messages && messages.length) data.messages = messages.concat(data.messages || []);
    data.menu = data.admin && !ONLY_RECORDS;   // Settings menu: Admin on the Settings page only
    var byId = {};
    (data.files || []).forEach(function (f) { byId[f.FileId] = f; });
    (data.entries || []).forEach(function (e) { e.f = byId[e.file_id]; });
    var html = tpl.render(data);
    document.querySelectorAll("dialog[open]").forEach(function (d) { try { d.close(); } catch (e) {} });
    cleanup();
    delete document.body.dataset.fs;
    root.innerHTML = html;
    runScripts(root);
  }

  // ------------------------------------------------------------------ side menu (no full reload)
  document.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    var a = e.target.closest && e.target.closest("nav.side a[href]");
    if (!a) return;
    var href = a.getAttribute("href");
    if (!/^\?tab=/.test(href)) return;
    e.preventDefault();
    history.pushState(null, "", href);
    load(currentTab());
  });
  window.addEventListener("popstate", function () { load(currentTab()); });

  // ------------------------------------------------------------------ forms -> fetch
  // ash.js rewrites form.action to the backend address in its capture listener; remember the original first.
  window.addEventListener("submit", function (e) {
    var f = e.target;
    if (f && f.tagName === "FORM" && !f.hasAttribute("data-ash-act")) f.setAttribute("data-ash-act", f.getAttribute("action") || "");
  }, true);
  document.addEventListener("submit", function (e) {
    var f = e.target;
    if (e.defaultPrevented || !f || f.tagName !== "FORM") return;   // e.g. confirm() said No
    var act = f.getAttribute("data-ash-act") || "";
    if (!/^\/settings\//.test(act) || (f.getAttribute("method") || "get").toLowerCase() !== "post") return;
    e.preventDefault();
    f.setAttribute("action", act);
    var fd;
    try { fd = new FormData(f, e.submitter || undefined); } catch (err) { fd = new FormData(f); }
    var btns = f.querySelectorAll("button[type=submit], button:not([type])");
    btns.forEach(function (b) { b.disabled = true; });
    var tab = currentTab();
    fetch(act, { method: "POST", body: fd }).then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = JSON.parse(t); } catch (err) {}
        if (j && j.messages) return j;
        var msg = (j && j.error) || (r.status === 400 && /<p>(.*?)<\/p>/.exec(t || "") || [])[1] ||
                  ("Not saved (HTTP " + r.status + "). Please try again.");
        return { tab: tab, messages: [["err", msg]] };
      });
    }).catch(function () {
      return { tab: tab, messages: [["err", "Not saved — cannot reach TeSePr. Please try again."]] };
    }).then(function (j) {
      var to = TABS.indexOf(j.tab) >= 0 ? (j.tab === "activity" ? "records" : j.tab) : tab;
      if (to !== tab) history.pushState(null, "", "?tab=" + to);
      return load(to, j.messages || []);
    }).then(function () {
      window.scrollTo(0, 0);
    }).finally(function () {
      btns.forEach(function (b) { b.disabled = false; });
    });
  });

  load(currentTab());
})();
