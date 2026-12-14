/* TeSePr frontend helper - load it FIRST on every page:
 *   <script src="/assets/js/ash.js" data-svc="bp"></script>      (svc = bp | wa | flown | portal)
 *
 * The page code keeps calling   fetch("/api/status")   like before. This file sends it to the backend:
 *   BACKEND + "/" + svc + "/api/status"   with   "Authorization: Bearer <login token>".
 *   "/@flown/x" style paths go to another backend app (here: Flown).
 * Frontend files (/assets/..., /static/..., /whatsapp/..., *.html) are NOT sent to the backend.
 *
 * BACKEND (the PC) is found like this:
 *   1. config.js  ASH_CONFIG.backend   (a fixed address, e.g. https://api.ashflyer.in)   -> used as is
 *   2. config.js  ASH_CONFIG.linkUrl   (Cloudflare Worker that knows the PC's current tunnel address)
 *   3. nothing set                     -> same address as this page (when the PC itself serves the frontend)
 */
(function () {
  "use strict";
  var me = document.currentScript;
  var SVC = (me && me.getAttribute("data-svc")) || "";
  var CFG = window.ASH_CONFIG || {};
  var TK = "ash_token", UK = "ash_user", BK = "ash_backend";
  var SVCS = { bp: 1, wa: 1, flown: 1, portal: 1 };

  function store(k, v) {
    try {
      if (v === undefined) return localStorage.getItem(k);
      if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v);
    } catch (e) { return null; }
    return v;
  }

  // ------------------------------------------------------------- backend address
  var backend = null;
  function lookup(force) {
    if (CFG.backend) return String(CFG.backend).replace(/\/+$/, "");
    if (!CFG.linkUrl) return "";                       // PC serves this page -> same address
    if (!force) { var c = store(BK); if (c) return c; }
    try {                                              // small JSON {url: "https://...trycloudflare.com"}
      var x = new XMLHttpRequest();
      x.open("GET", CFG.linkUrl + (CFG.linkUrl.indexOf("?") < 0 ? "?" : "&") + "t=" + Date.now(), false);
      x._ashRaw = true;
      x.send();
      var u = x.status === 200 ? (JSON.parse(x.responseText).url || "") : "";
      if (u) { store(BK, u.replace(/\/+$/, "")); return u.replace(/\/+$/, ""); }
    } catch (e) {}
    return store(BK) || "";
  }
  function getBackend(force) { if (backend === null || force) backend = lookup(force); return backend; }

  // ------------------------------------------------------------- login
  function token() { return store(TK) || ""; }
  function topWin() { try { return window.top.location.href && window.top; } catch (e) { return window; } }
  function goLogin() {
    store(TK, null);
    var w = topWin();
    if (!/\/login(\.html)?$/.test(w.location.pathname)) w.location.href = "/login.html";   // Pages shows it as /login
  }

  // Login 3 hours mattum: token-la irukkura expiry time vandhadhum thaane logout (page summa irundhaalum)
  function tokenExp(t) {
    try {
      var b = String(t).split(".")[0].replace(/-/g, "+").replace(/_/g, "/");
      while (b.length % 4) b += "=";
      return (parseInt(atob(b).split("|").pop(), 10) || 0) * 1000;
    } catch (e) { return 0; }
  }
  function checkExpiry() {
    var t = token();
    if (!t) return;
    var exp = tokenExp(t);
    if (exp && Date.now() >= exp) goLogin();
  }
  if (!/\/login(\.html)?$/.test(location.pathname)) {
    checkExpiry();
    setInterval(checkExpiry, 30000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) checkExpiry(); });
  }

  // ------------------------------------------------------------- URL mapping
  function isFrontend(path) {
    return /^\/(assets|static|whatsapp|vendor)\//.test(path) || /\.html?(\?|#|$)/.test(path) ||
           path === "/" || path === "/config.js" || /^\/(favicon|manifest|sw\.js)/.test(path);
  }
  // "/api/x" -> "<backend>/<svc>/api/x" ;  "/@wa/api/x" -> "<backend>/wa/api/x" ; else unchanged
  function toBackend(href, withToken) {
    if (typeof href !== "string") return href;
    var path = href;
    if (/^https?:/i.test(href)) {                      // same-page absolute URL -> its path
      try { var a = new URL(href); if (a.origin !== location.origin) return href; path = a.pathname + a.search + a.hash; }
      catch (e) { return href; }
    }
    if (path.charAt(0) !== "/" || path.charAt(1) === "/") return href;
    // already a backend path ("/portal/x" from ASH.url when the PC serves this page) -> leave it
    if (/^\/(bp|wa|flown|portal)(\/|\?|$)/.test(path) && !getBackend()) return href;
    var svc = SVC, m = /^\/@([a-z]+)(\/.*|$)/.exec(path);
    if (m && SVCS[m[1]]) { svc = m[1]; path = m[2] || "/"; }
    else if (isFrontend(path)) return href;
    if (/^\/@api\//.test(path)) { svc = ""; path = "/" + path.slice(2); }   // "/@api/apps" -> "/api/apps" (backend's own)
    else if (/^\/api\/(health|auth\/)/.test(path)) svc = "";
    var url = getBackend() + (svc ? "/" + svc : "") + path;
    if (withToken && token()) url += (url.indexOf("?") < 0 ? "?" : "&") + "ash_t=" + encodeURIComponent(token());
    return url;
  }

  // ------------------------------------------------------------- fetch / XHR
  var nativeFetch = window.fetch.bind(window);
  function withAuth(init, url) {
    init = Object.assign({}, init || {});
    var h = new Headers(init.headers || {});
    if (token() && url !== null) h.set("Authorization", "Bearer " + token());
    init.headers = h;
    if (init.mode === "no-cors") delete init.mode;
    return init;
  }
  window.fetch = function (input, init) {
    var raw = typeof input === "string" ? input : (input instanceof URL ? String(input) : null);
    if (raw === null && input && input.url) {        // Request object
      init = Object.assign({ method: input.method, headers: input.headers, body: input.body }, init || {});
      raw = input.url;
    }
    var url = toBackend(raw, false);
    if (url === raw) return nativeFetch(input, init);  // frontend file / other site
    var send = function (u) { return nativeFetch(u, withAuth(init, u)); };
    return send(url).catch(function (err) {          // PC address changed? look it up again, try once more
      var old = backend, now = getBackend(true);
      if (now && now !== old) return send(toBackend(raw, false));
      throw err;
    }).then(function (resp) {
      if (resp.status === 401 && !/\/api\/auth\/login/.test(url)) {
        resp.clone().json().then(function (j) { if (j && j.login) goLogin(); }).catch(function () {});
      }
      return resp;
    });
  };

  var xOpen = XMLHttpRequest.prototype.open, xSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    if (!this._ashRaw) {
      var u = toBackend(String(url), false);
      this._ashAuth = u !== String(url);
      arguments[1] = u;
    }
    return xOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    if (this._ashAuth && token()) { try { this.setRequestHeader("Authorization", "Bearer " + token()); } catch (e) {} }
    return xSend.apply(this, arguments);
  };

  // Links / new tabs / plain forms (PDF view, Excel download): token goes in the address
  var wOpen = window.open;
  window.open = function (url) {
    if (url) arguments[0] = toBackend(String(url), true);
    return wOpen.apply(window, arguments);
  };
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    var h = a.getAttribute("href");
    if (!h || h.charAt(0) === "#" || /^(javascript|mailto|tel|blob|data):/i.test(h)) return;
    var u = toBackend(h, true);
    if (u !== h) a.href = u;
  }, true);
  document.addEventListener("submit", function (e) {
    var f = e.target, act = f.getAttribute("action");
    if (act && !e.defaultPrevented) { var u = toBackend(act, true); if (u !== act) f.action = u; }
  }, true);

  // ------------------------------------------------------------- theme (instant, before the page draws)
  var THK = "ash_theme";
  function setTheme(t) {
    if (t !== "dark" && t !== "light") return;
    document.documentElement.setAttribute("data-theme", t);
    store(THK, t);
  }
  setTheme(store(THK) || "light");
  window.addEventListener("message", function (e) {
    var t = e.data && e.data.ashTheme;
    if (t !== "dark" && t !== "light") return;
    setTheme(t);
    document.querySelectorAll("iframe").forEach(function (f) {
      try { f.contentWindow.postMessage({ ashTheme: t }, "*"); } catch (err) {}
    });
  });
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("iframe").forEach(function (f) {
      f.addEventListener("load", function () {
        try { f.contentWindow.postMessage({ ashTheme: document.documentElement.getAttribute("data-theme") }, "*"); } catch (e) {}
      });
    });
  });

  // ------------------------------------------------------------- brand colours (Client Theme = Yes)
  // {b0, b1, b1rgb, ...} -> CSS variables used by every page (assets/css/theme.css). null -> TeSePr default.
  var BRK = "ash_brand", BRAND_KEYS = ["b0", "b1", "b1rgb", "b1d", "b1l", "b1l2", "b2", "b2rgb", "b3", "b3rgb", "b1s", "b1s2", "b1s3"];
  function setBrand(p) {
    var st = document.documentElement.style;
    BRAND_KEYS.forEach(function (k) { if (p && p[k]) st.setProperty("--" + k, p[k]); else st.removeProperty("--" + k); });
    store(BRK, p ? JSON.stringify(p) : "");
    setLogo(p && p.logo);
  }
  // Logo images often have a big empty / white border -> cut it off so the logo itself shows big and clear
  function trimLogo(src, done) {
    var im = new Image();
    im.onload = function () {
      try {
        var w = im.naturalWidth, h = im.naturalHeight, c = document.createElement("canvas");
        c.width = w; c.height = h;
        var g = c.getContext("2d"); g.drawImage(im, 0, 0);
        var d = g.getImageData(0, 0, w, h).data, x0 = w, y0 = h, x1 = -1, y1 = -1;
        for (var y = 0; y < h; y++) for (var x = 0; x < w; x++) {
          var i = (y * w + x) * 4;
          if (d[i + 3] < 25 || (d[i] > 238 && d[i + 1] > 238 && d[i + 2] > 238)) continue;   // empty or white
          if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
        }
        if (x1 < 0 || (x1 - x0 > w * 0.97 && y1 - y0 > h * 0.97)) return done(src);    // nothing to cut
        var pad = Math.round(Math.max(x1 - x0, y1 - y0) * 0.03);
        x0 = Math.max(0, x0 - pad); y0 = Math.max(0, y0 - pad); x1 = Math.min(w - 1, x1 + pad); y1 = Math.min(h - 1, y1 + pad);
        var o = document.createElement("canvas"); o.width = x1 - x0 + 1; o.height = y1 - y0 + 1;
        o.getContext("2d").drawImage(c, x0, y0, o.width, o.height, 0, 0, o.width, o.height);
        done(o.toDataURL("image/png"));
      } catch (e) { done(src); }
    };
    im.onerror = function () { done(src); };
    im.src = src;
  }
  var trimmed = {};
  // Client logo in place of the TeSePr logo (img.brandimg = top bar / login, img.brandlogo = login dark panel)
  function setLogo(src) {
    if (src) document.documentElement.setAttribute("data-brandlogo", "");
    else document.documentElement.removeAttribute("data-brandlogo");
    var put = function (url) {
      document.querySelectorAll("img.brandimg, img.brandlogo").forEach(function (im) {
        if (!im.dataset.orig) im.dataset.orig = im.getAttribute("src") || "";
        var want = url || im.dataset.orig;
        if (im.getAttribute("src") !== want) im.setAttribute("src", want);
      });
    };
    if (!src) return put("");
    var key = src.length + ":" + src.slice(-40);
    if (trimmed[key]) return put(trimmed[key]);
    trimLogo(src, function (url) { trimmed[key] = url; put(url); });
  }
  document.addEventListener("DOMContentLoaded", function () {
    try { var b = store(BRK); setLogo(b ? JSON.parse(b).logo : null); } catch (e) {}
  });
  try { var savedBrand = store(BRK); if (savedBrand) setBrand(JSON.parse(savedBrand)); } catch (e) {}
  window.addEventListener("message", function (e) {
    if (!e.data || !("ashBrand" in e.data)) return;
    setBrand(e.data.ashBrand || null);
    document.querySelectorAll("iframe").forEach(function (f) {
      try { f.contentWindow.postMessage({ ashBrand: e.data.ashBrand || null }, "*"); } catch (err) {}
    });
  });
  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("iframe").forEach(function (f) {
      f.addEventListener("load", function () {
        try { var b = store(BRK); f.contentWindow.postMessage({ ashBrand: b ? JSON.parse(b) : null }, "*"); } catch (e) {}
      });
    });
  });

  // ------------------------------------------------------------- public helpers
  window.ASH = {
    svc: SVC,
    backend: function () { return getBackend(); },
    url: function (path, withToken) { return toBackend(path, withToken !== false); },   // for <a>, <img>, location
    token: token,
    user: function () { return store(UK) || ""; },
    setLogin: function (t, user) { store(TK, t); store(UK, user || ""); },
    logout: function () { store(TK, null); store(UK, null); goLogin(); },
    setTheme: setTheme,
    goLogin: goLogin,
  };

  // ------------------------------------------------------------- "TeSePr" word in the logo colours
  // Every visible "TeSePr" text (also text added later by scripts) -> <span class="tsp"> (theme.css: logo gradient)
  var TSP_SKIP = /^(SCRIPT|STYLE|TITLE|TEXTAREA|INPUT|OPTION|SELECT|NOSCRIPT|CODE|PRE)$/;
  function paintTsp(root) {
    if (!root || !document.createTreeWalker) return;
    if (root.nodeType === 3) root = root.parentNode;
    if (!root || root.nodeType !== 1 || root.closest && root.closest(".tsp, svg")) return;
    var walk = document.createTreeWalker(root, 4, null), list = [], n;
    while ((n = walk.nextNode())) {
      if (n.nodeValue.indexOf("TeSePr") < 0) continue;
      var p = n.parentNode;
      if (!p || TSP_SKIP.test(p.nodeName) || p.isContentEditable || (p.closest && p.closest(".tsp, svg"))) continue;
      list.push(n);
    }
    list.forEach(function (t) {
      var parts = t.nodeValue.split("TeSePr"), frag = document.createDocumentFragment();
      parts.forEach(function (txt, i) {
        if (i) { var sp = document.createElement("span"); sp.className = "tsp"; sp.textContent = "TeSePr"; frag.appendChild(sp); }
        if (txt) frag.appendChild(document.createTextNode(txt));
      });
      t.parentNode.replaceChild(frag, t);
    });
  }
  document.addEventListener("DOMContentLoaded", function () {
    paintTsp(document.body);
    if (window.MutationObserver) new MutationObserver(function (muts) {
      muts.forEach(function (m) {
        if (m.type === "characterData") paintTsp(m.target);
        else for (var i = 0; i < m.addedNodes.length; i++) paintTsp(m.addedNodes[i]);
      });
    }).observe(document.body, { childList: true, subtree: true, characterData: true });
  });

  // ------------------------------------------------------------------ styled dropdown list (every page)
  // Browser-oda <select> list-ai style panna mudiyaadhu -> click pannaa adhu badhila indha menu varum.
  // <select> appadiye irukkum (value, change event, form ellaam same); list mattum puthusu.
  // Mouse / pen mattum (phone-la browser picker-e nalladhu). Keyboard: select-la arrow keys munnaadi maadhiriye.
  (function () {
    var FINE = window.matchMedia && window.matchMedia("(pointer: fine)").matches;
    if (!FINE) return;
    var menu = null, cur = null, styled = false;
    function css() {
      if (styled) return; styled = true;
      var st = document.createElement("style");
      st.textContent =
        "#ashSel{position:fixed;z-index:2147483000;min-width:120px;max-height:280px;overflow-y:auto;padding:6px;border-radius:12px;" +
        "background:var(--card,#fff);color:var(--text,#0f172a);border:1px solid var(--line,#e5e8f1);" +
        "box-shadow:0 18px 40px rgba(15,23,42,.18);font:600 .86rem var(--font,system-ui,sans-serif);" +
        "opacity:0;transform:translateY(-4px);transition:opacity .12s ease,transform .12s ease}" +
        "#ashSel.show{opacity:1;transform:none}" +
        "#ashSel button{display:flex;align-items:center;justify-content:space-between;gap:12px;width:100%;margin:0;padding:9px 12px;" +
        "border:0;border-radius:9px;background:none;color:inherit;font:inherit;text-align:left;cursor:pointer;white-space:nowrap}" +
        "#ashSel button:hover,#ashSel button.kb{background:var(--soft,#f1f5f9)}" +
        "#ashSel button.on{color:var(--accent,#3b6fb6);background:var(--accent-soft,#eef4fb);font-weight:800}" +
        "#ashSel button:disabled{opacity:.45;cursor:not-allowed}" +
        "#ashSel svg{width:15px;height:15px;flex:none;visibility:hidden}#ashSel button.on svg{visibility:visible}" +
        "#ashSel .grp{padding:8px 12px 4px;font-size:.7rem;font-weight:800;letter-spacing:.04em;text-transform:uppercase;color:var(--muted,#64748b)}";
      document.head.appendChild(st);
    }
    var TICK = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>';
    function close() {
      if (!menu) return;
      menu.classList.remove("show");
      var m = menu; setTimeout(function () { if (m !== menu || !cur) m.remove(); }, 130);
      menu = null; cur = null;
    }
    function pick(sel, value) {
      if (sel.value !== value) {
        sel.value = value;
        sel.dispatchEvent(new Event("input", { bubbles: true }));
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      }
      close(); try { sel.focus({ preventScroll: true }); } catch (e) { sel.focus(); }
    }
    function open(sel) {
      css(); close();
      cur = sel;
      menu = document.createElement("div"); menu.id = "ashSel"; menu.setAttribute("role", "listbox");
      for (var i = 0; i < sel.children.length; i++) {
        var node = sel.children[i];
        var opts = node.tagName === "OPTGROUP" ? node.children : [node];
        if (node.tagName === "OPTGROUP") {
          var g = document.createElement("div"); g.className = "grp"; g.textContent = node.label; menu.appendChild(g);
        }
        for (var j = 0; j < opts.length; j++) {
          var o = opts[j]; if (o.tagName !== "OPTION" || o.hidden) continue;
          var b = document.createElement("button"); b.type = "button"; b.setAttribute("role", "option");
          b.innerHTML = "<span></span>" + TICK; b.firstChild.textContent = o.textContent;
          b.dataset.v = o.value; b.disabled = o.disabled || (node.tagName === "OPTGROUP" && node.disabled);
          if (o.value === sel.value) { b.className = "on"; b.setAttribute("aria-selected", "true"); }
          menu.appendChild(b);
        }
      }
      document.body.appendChild(menu);
      var r = sel.getBoundingClientRect();
      menu.style.minWidth = Math.max(120, r.width) + "px";
      var w = menu.offsetWidth, h = menu.offsetHeight;
      var left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
      var top = r.bottom + 6; if (top + h > window.innerHeight - 8 && r.top - h - 6 > 8) top = r.top - h - 6;
      menu.style.left = left + "px"; menu.style.top = top + "px";
      requestAnimationFrame(function () { if (menu) menu.classList.add("show"); });
      var on = menu.querySelector("button.on"); if (on) on.scrollIntoView({ block: "nearest" });
      menu.addEventListener("mousedown", function (e) { e.preventDefault(); });   // select focus pogaama
      menu.addEventListener("click", function (e) {
        var b = e.target.closest("button"); if (!b || b.disabled || !cur) return;
        pick(cur, b.dataset.v);
      });
    }
    function usable(sel) {
      return sel && sel.tagName === "SELECT" && !sel.multiple && !(sel.size > 1) && !sel.disabled &&
             !sel.hasAttribute("data-native") && !sel.hidden;
    }
    document.addEventListener("mousedown", function (e) {
      var sel = e.target.closest && e.target.closest("select");
      if (menu && !(e.target.closest && e.target.closest("#ashSel"))) {
        var same = sel && sel === cur; close();
        if (same) { e.preventDefault(); return; }   // open-aa irundhaa click = close
      }
      if (!usable(sel) || e.button !== 0) return;
      e.preventDefault();          // browser list varaadhu
      try { sel.focus({ preventScroll: true }); } catch (x) { sel.focus(); }
      open(sel);
    }, true);
    document.addEventListener("keydown", function (e) {
      if (!menu || !cur) return;
      var items = [].slice.call(menu.querySelectorAll("button:not(:disabled)"));
      var at = items.indexOf(menu.querySelector("button.kb") || menu.querySelector("button.on"));
      if (e.key === "Escape" || e.key === "Tab") { close(); if (e.key === "Escape") e.preventDefault(); return; }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        at = e.key === "ArrowDown" ? Math.min(items.length - 1, at + 1) : Math.max(0, at - 1);
        items.forEach(function (b, i) { b.classList.toggle("kb", i === at); });
        if (items[at]) items[at].scrollIntoView({ block: "nearest" });
        return;
      }
      if ((e.key === "Enter" || e.key === " ") && items[at]) { e.preventDefault(); pick(cur, items[at].dataset.v); }
    }, true);
    window.addEventListener("resize", close);
    document.addEventListener("scroll", function (e) { if (menu && !(e.target.closest && e.target.closest("#ashSel"))) close(); }, true);
    window.addEventListener("blur", close);
  })();

  // Pages (not the login page) need a login
  if (SVC && !token()) goLogin();
})();
