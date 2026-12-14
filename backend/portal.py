"""
TeSePr: oru page-la ellaa app-um tab-aa varum.
  - Web Checkin     (Boarding Pass app /web-checkin,   port 5000)
  - Boarding Pass   (Boarding Pass app /boarding-pass, port 5000)
  - WhatsApp Sender (WhatsApp\\app.py,                 port 5050)
  - Flown           (Flown\\web.py,                    port 5100)

Ovvoru app-um thani server-aa odum; portal avangala full-page frame-la kaattum.
Tab maathunaalum ovvoru app-oda state appadiye irukkum.

Ellaathaiyum onna start panna: run_all.bat (illa)  .venv\\Scripts\\python.exe run_all.py
"""
import envfile  # noqa: F401  (.env settings - first)
import json
import os
from html import escape

from flask import Flask, Response, request, session

import assistant
import public_access
import auth

PORTAL_PORT = int(os.environ.get("PORTAL_PORT", "8000"))
BP_PORT = int(os.environ.get("BP_PORT", "5000"))
WHATSAPP_PORT = int(os.environ.get("APP_PORT", "5050"))
FLOWN_PORT = int(os.environ.get("FLOWN_PORT", "5100"))

app = Flask(__name__)
import theme  # noqa: E402
theme.install(app)   # Settings -> 7. Theme (Light / Dark)
auth.init_app(app)   # Login page + Settings; login pannaama portal theriyaadhu
assistant.init_app(app)   # Right side bottom AI Assistant (/api/assistant)

# Browser tab icon: gradient square + white plane (Boarding Pass app logo maadhiriye)
FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><image href="data:image/png;base64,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" width="64" height="64"/></svg>"""   # TeSePr icon

# Theme = Boarding Pass app-oda theme (ellaa app-um ore maadhiri irukkanum)
PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, interactive-widget=resizes-content">
  <meta name="color-scheme" content="light">
  <title>TeSePr</title>
  <link rel="icon" type="image/png" sizes="64x64" href="/static/icons/favicon-64.png?v=7">
__PWA_HEAD__
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <style>
    :root {
      --bg: var(--c-f4f6fb, #f4f6fb);
      --card: #ffffff;
      --soft: var(--c-f8f9fd, #f8f9fd);
      --line: var(--c-e5e8f1, #e5e8f1);
      --text: var(--c-0f172a, #0f172a);
      --muted: var(--c-64748b, #64748b);
      --accent: #4f46e5;
      --ok: #10b981;
      --err: #e11d48;
      --grad: linear-gradient(135deg, #4f46e5 0%, #6366f1 45%, #0ea5e9 100%);
      --shadow: 0 1px 2px rgba(15, 23, 42, .04), 0 8px 24px rgba(15, 23, 42, .06);
      --font: "Plus Jakarta Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
      --bar-h: 60px;
    }
    * { box-sizing: border-box; }
    html, body { margin: 0; height: 100%; font-family: var(--font); background: var(--bg); color: var(--text); overflow: hidden; }

    /* brand | tabs (exact center) | Settings + user + Log out */
    .topbar {
      height: var(--bar-h); background: var(--card); border-bottom: 1px solid var(--line); box-shadow: var(--shadow);
      display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr); align-items: center; gap: 16px;
      padding: 0 20px; position: relative; z-index: 2;
    }
    .brand { cursor: pointer; border-radius: 12px; transition: opacity .15s; }
    .brand:hover { opacity: .85; }
    .brand:focus-visible { outline: 2px solid var(--accent); outline-offset: 4px; }
    .brand { display: flex; align-items: center; gap: 12px; font-weight: 800; font-size: 1.4rem; letter-spacing: -.02em; white-space: nowrap; }
    .logo {
      width: 42px; height: 42px; border-radius: 13px; display: grid; place-items: center; background: var(--grad);
      box-shadow: 0 6px 16px rgba(79, 70, 229, .3);
    }
    .logo svg { width: 24px; height: 24px; color: #fff; transform: rotate(45deg); }
    .brandimg { height: 42px; width: auto; display: block; }
    @media (max-width: 640px) { .brandimg { height: 34px; } }

    .tabs {
      display: flex; gap: 4px; padding: 4px; border-radius: 14px; background: var(--soft); border: 1px solid var(--line);
      margin: 0 auto; overflow-x: auto; max-width: 100%;
    }
    .tab {
      display: inline-flex; align-items: center; gap: 8px; padding: 8px 14px; border-radius: 10px; border: 0; background: none;
      font: 700 .85rem var(--font); color: var(--muted); cursor: pointer; white-space: nowrap; transition: .2s ease;
    }
    .tab svg { width: 17px; height: 17px; flex: none; }
    .tabs { gap: 2px; padding: 3px; border-radius: 12px; }
    .tabs .tab { padding: 6px 11px; gap: 6px; font-size: .78rem; border-radius: 9px; }
    .tabs .tab svg { width: 15px; height: 15px; }
    .tabs .tab .state { width: 7px; height: 7px; }
    .tab:hover { color: var(--accent); background: var(--card, #fff); }
    .tab.active { color: #fff; background: var(--grad); box-shadow: 0 6px 16px rgba(79, 70, 229, .28); }
    .tab .state { width: 8px; height: 8px; border-radius: 50%; background: var(--c-cbd5e1, #cbd5e1); flex: none; }
    .tab .state.up { background: var(--ok); box-shadow: 0 0 0 3px rgba(16, 185, 129, .2); }
    .tab .state.down { background: var(--err); }
    .tab.active .state.up { background: var(--c-a7f3d0, #a7f3d0); box-shadow: none; }

    .right { justify-self: end; display: flex; align-items: center; gap: 8px; min-width: 0; }
    .right .tab { border: 1px solid var(--line); background: var(--soft); }
    .iconbtn { width: 40px; height: 40px; display: grid; place-items: center; border-radius: 10px; border: 1px solid var(--line);
               background: var(--soft); color: var(--muted); cursor: pointer; transition: .2s ease; flex: none; }
    .iconbtn:hover { color: var(--accent); border-color: var(--accent); }
    .iconbtn svg { width: 18px; height: 18px; }
    .iconbtn.spin svg { animation: rf-spin .8s ease-in-out; }
    @keyframes rf-spin { to { transform: rotate(360deg); } }
    @media (max-width: 640px) { .iconbtn { width: 42px; height: 42px; border-radius: 12px; } .iconbtn svg { width: 20px; height: 20px; } }
    .right .tab.active { border-color: transparent; color: #fff; background: var(--grad); background-origin: border-box; }
    .user-menu { position: relative; min-width: 0; }
    .who { display: inline-flex; align-items: center; gap: 8px; font: 700 .85rem var(--font); color: var(--text); white-space: nowrap; min-width: 0;
           padding: 4px 10px 4px 4px; border-radius: 999px; border: 1px solid transparent; background: none; cursor: pointer; transition: .2s ease; }
    .who:hover, .user-menu.open .who { background: var(--soft); border-color: var(--line); }
    .who .av { width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center; flex: none;
               background: var(--c-eef0ff, #eef0ff); color: var(--accent); font-size: .8rem; font-weight: 800; }
    .who .nm, .who .caret { display: none !important; }     /* A (avatar) mattum; click panna details */
    .who { padding: 3px; }
    .who .av { width: 36px; height: 36px; font-size: .9rem; background: var(--grad); color: #fff; box-shadow: 0 4px 12px rgba(79, 70, 229, .3); }
    .user-menu.open .who .av { box-shadow: 0 0 0 3px var(--card, #fff), 0 0 0 5px var(--accent); }
    .user-menu.open .who .caret { transform: rotate(180deg); }
    .menu { display: none; position: absolute; right: 0; top: calc(100% + 8px); min-width: 180px; z-index: 20; padding: 6px;
            background: var(--card, #fff); border: 1px solid var(--line); border-radius: 12px; box-shadow: 0 12px 28px rgba(15, 23, 42, .14); }
    .user-menu.open .menu { display: block; }
    .menu { min-width: 220px; }
    .menu .who-full { display: flex; align-items: center; gap: 10px; padding: 10px 10px 12px; border-bottom: 1px solid var(--line); margin-bottom: 6px; }
    .menu .who-full .av.big { width: 42px; height: 42px; border-radius: 50%; display: grid; place-items: center; flex: none;
                              background: var(--grad); color: #fff; font-weight: 800; font-size: 1.05rem; }
    .menu .who-full b { display: block; color: var(--text); font-size: .95rem; }
    .menu .who-full small { display: flex; align-items: center; gap: 5px; font-size: .74rem; color: var(--muted); font-weight: 600; margin-top: 2px; }
    .menu .who-full small i { width: 7px; height: 7px; border-radius: 50%; background: #10b981; }
    .menu-item { display: flex; align-items: center; gap: 8px; width: 100%; padding: 9px 10px; border: 0; border-radius: 8px; background: none;
                 font: 700 .85rem var(--font); color: var(--text); cursor: pointer; text-align: left; }
    .menu-item:hover { background: var(--soft); color: var(--accent); }
    .menu-item svg { width: 16px; height: 16px; }
    .logout {
      display: flex; align-items: center; gap: 8px; padding: 9px 10px; border-radius: 8px; text-decoration: none; white-space: nowrap;
      font: 700 .85rem var(--font); color: var(--err); transition: .2s ease;
    }
    .logout svg { width: 16px; height: 16px; }
    .logout:hover { background: var(--c-fff1f3, #fff1f3); }

    .frames { position: absolute; top: var(--bar-h); left: 0; right: 0; bottom: 0; }
    .frames iframe { width: 100%; height: 100%; border: 0; display: none; background: var(--bg); }
    .frames iframe.active { display: block; }

    .down-msg {
      display: none; position: absolute; inset: 0; background: var(--bg); color: var(--muted);
      align-items: center; justify-content: center; flex-direction: column; gap: 10px; text-align: center; padding: 16px;
    }
    .down-msg.show { display: flex; }
    .down-msg h2 { margin: 0; font-size: 1.2rem; color: var(--text); }
    .down-msg code { background: var(--c-eef0ff, #eef0ff); color: var(--accent); padding: 4px 10px; border-radius: 8px; font-size: .8rem; }
    .down-msg button {
      margin-top: 6px; padding: 10px 18px; border-radius: 12px; border: 0; color: #fff; background: var(--grad);
      font: 700 .9rem var(--font); cursor: pointer; box-shadow: 0 6px 16px rgba(79, 70, 229, .28);
    }

    @media (max-width: 1280px) {
      .brand span, .who .nm, .right .tab .lbl { display: none; }
      .tabs { margin: 0; }
    }
    @media (max-width: 900px) {
      .topbar { display: flex; }
      .tabs { flex: 1; min-width: 0; }
      .who .caret { display: none; }
    }
    .tab .short { display: none; }
    .down-msg code { max-width: 100%; overflow-wrap: anywhere; }

    /* Phone: top = logo + Settings + user; 4 apps = bottom tab bar (thumb-friendly, ellaam theriyum) */
    @media (max-width: 640px) {
      :root { --bar-h: 56px; --nav-h: 64px; --ai-lift: calc(var(--nav-h) + env(safe-area-inset-bottom, 0px)); }
      .topbar { padding: 0 10px 0 12px; gap: 8px; }
      .brand { gap: 10px; font-size: 1.15rem; min-width: 0; }
      .brand span { display: inline; }
      .logo { width: 36px; height: 36px; border-radius: 11px; }
      .logo svg { width: 20px; height: 20px; }
      .right { margin-left: auto; gap: 6px; }
      .right .tab { width: 42px; height: 42px; padding: 0; justify-content: center; border-radius: 12px; }
      .right .tab svg { width: 20px; height: 20px; }
      .who { padding: 2px; }
      .who .av { width: 38px; height: 38px; font-size: .9rem; }
      .menu { min-width: 200px; }
      .logout { padding: 12px 10px; }

      .tabs {
        position: fixed; left: 0; right: 0; bottom: 0; z-index: 3; margin: 0; max-width: none; overflow: visible;
        display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 2px;
        padding: 4px 4px calc(4px + env(safe-area-inset-bottom, 0px)); border: 0; border-top: 1px solid var(--line); border-radius: 0;
        background: var(--glass, rgba(255, 255, 255, .98)); box-shadow: 0 -6px 18px rgba(15, 23, 42, .06);
      }
      .tabs .tab {
        position: relative; flex-direction: column; justify-content: center; gap: 2px; min-width: 0; height: 56px; padding: 4px 2px;
        border-radius: 12px; font-size: .7rem; letter-spacing: -.01em; color: var(--muted);
      }
      .tabs .tab svg { display: block; width: 22px; height: 22px; padding: 4px 14px; box-sizing: content-box; border-radius: 999px;
                       transition: background .2s ease; }
      .tabs .tab:hover { background: none; }
      .tabs .tab.active { background: none; box-shadow: none; color: var(--accent); }
      .tabs .tab.active svg { background: var(--c-e8e9ff, #e8e9ff); }
      .tabs .tab .state { position: absolute; top: 5px; left: calc(50% + 14px); width: 10px; height: 10px; border: 2px solid #fff; }
      .tabs .tab.active .state.up { background: var(--ok); }
      .tab .full { display: none; }
      .tab .short { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }

      .frames { bottom: calc(var(--nav-h) + env(safe-area-inset-bottom, 0px)); }
      .down-msg { gap: 8px; padding: 20px 18px; font-size: .9rem; line-height: 1.5; }
      .down-msg h2 { font-size: 1.1rem; }
      .down-msg code { font-size: .74rem; line-height: 1.5; }
      .down-msg button { min-height: 44px; padding: 10px 26px; }
    }
    @media (max-width: 300px) {
      .brand span { display: none; }
    }
  </style>
</head>
<body>
  <div class="topbar">
    <div class="brand" role="button" tabindex="0" title="Go to Web Checkin"
         onclick="show('checkin')" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();show('checkin')}">
      <img class="brandimg" src="/static/brand/tesepr-logo.png?v=1" alt="TeSePr">
    </div>
    <nav class="tabs">
      <button class="tab" data-app="checkin">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>
        <span class="full">Web Checkin</span><span class="short">Check-in</span> <span class="state"></span></button>
      <button class="tab" data-app="bp">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14"/></svg>
        <span class="full">Boarding Pass</span><span class="short">Boarding</span> <span class="state"></span></button>
      <button class="tab" data-app="whatsapp">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.4 8.4 0 0 1-12.3 7.4L3 21l2.1-5.6A8.4 8.4 0 1 1 21 11.5z"/></svg>
        <span class="full">WhatsApp Sender</span><span class="short">WhatsApp</span> <span class="state"></span></button>
      <button class="tab" data-app="flown">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 22h20"/><path d="M6.4 17.4 3 14l2-1 4 1.5L15.5 8 6 4l2.5-1.5 11 3 2.4-2.1a1.5 1.5 0 0 1 2.1 2.1L20 9l-1 9-2 1-2.5-6.5-5 4.5"/></svg>
        <span class="full">Flown</span><span class="short">Flown</span> <span class="state"></span></button>
    </nav>
    <div class="right">
      <button class="tab" data-app="settings" title="Settings">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/></svg>
        <span class="lbl">Settings</span></button>
      <button type="button" class="iconbtn" id="refreshAll" title="Refresh — load the latest changes" aria-label="Refresh">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/></svg>
      </button>
      <div class="user-menu" id="user-menu">
        <button type="button" class="who" id="who" title="__USER__" aria-haspopup="true" aria-expanded="false">
          <span class="av">__INITIAL__</span><span class="nm">__USER__</span>
          <svg class="caret" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>
        </button>
        <div class="menu" role="menu">
          <div class="who-full">
            <span class="av big">__INITIAL__</span>
            <div><b>__USER__</b><small><i></i>Logged in</small></div>
          </div>
          <a class="logout" href="/logout" role="menuitem">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>
            <span>Log out</span></a>
        </div>
      </div>
    </div>
  </div>

  <div class="frames">
    <iframe id="frame-checkin" title="Web Checkin"></iframe>
    <iframe id="frame-bp" title="Boarding Pass"></iframe>
    <iframe id="frame-whatsapp" title="WhatsApp Sender"></iframe>
    <iframe id="frame-flown" title="Flown"></iframe>
    <iframe id="frame-settings" title="Settings"></iframe>
    <div class="down-msg" id="down-msg">
      <h2 id="down-title">App is not running</h2>
      <div>Start everything with <code>run_all.bat</code> in the BP folder, or start this app alone:</div>
      <code id="down-cmd"></code>
      <button type="button" id="down-retry">Retry</button>
    </div>
  </div>

  <script>
    const host = location.hostname || "127.0.0.1";
    const PUB = __PUBLIC__;   // internet-la open pannaa: {bp, whatsapp, flown, t}; indha PC-la: null
    const appUrl = (key, port, path) => (PUB && PUB[key])
      ? PUB[key] + path + (path.includes("?") ? "&" : "?") + "ash_t=" + encodeURIComponent(PUB.t)
      : `http://${host}:${port}${path}`;
    const BP_CMD = '.venv\\\\Scripts\\\\python.exe web.py';
    const APPS = {
      checkin:  { url: appUrl("bp", __BP_PORT__, "/web-checkin"),   name: "Web Checkin",     cmd: BP_CMD },
      bp:       { url: appUrl("bp", __BP_PORT__, "/boarding-pass"), name: "Boarding Pass",   cmd: BP_CMD },
      whatsapp: { url: appUrl("whatsapp", __WA_PORT__, "/"),        name: "WhatsApp Sender",
                  cmd: 'cd WhatsApp  then  ..\\\\.venv\\\\Scripts\\\\python.exe app.py' },
      flown:    { url: appUrl("flown", __FL_PORT__, "/"),           name: "Flown",
                  cmd: 'cd Flown  then  ..\\\\.venv\\\\Scripts\\\\python.exe web.py' },
      settings: { url: "/settings", name: "Settings", local: true },   // portal-oda sondha page
    };
    const NAMES = Object.keys(APPS).filter(a => !APPS[a].local);
    const up = {};
    let current = null;

    async function isUp(app) {
      if (APPS[app].local) return true;
      try { await fetch(APPS[app].url, { mode: "no-cors", cache: "no-store" }); return true; }
      catch (e) { return false; }
    }

    async function refreshState(app) {
      up[app] = await isUp(app);
      const dot = document.querySelector(`.tab[data-app="${app}"] .state`);
      if (dot) {
        dot.className = "state " + (up[app] ? "up" : "down");
        dot.title = up[app] ? "Running" : "Not running";
      }
      return up[app];
    }

    async function show(app) {
      current = app;
      try { localStorage.setItem("bp-portal-tab", app); } catch (e) {}
      history.replaceState(null, "", "#" + app);
      document.title = APPS[app].name + " · TeSePr";
      document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.app === app));
      document.querySelectorAll(".frames iframe").forEach(f => f.classList.remove("active"));

      const frame = document.getElementById("frame-" + app);
      const msg = document.getElementById("down-msg");
      if (await refreshState(app)) {
        msg.classList.remove("show");
        if (!frame.src) frame.src = APPS[app].url;   // oru dhadava load; tab maathunaalum state irukkum
        frame.classList.add("active");
      } else {
        frame.removeAttribute("src");
        document.getElementById("down-title").textContent = APPS[app].name + " is not running";
        document.getElementById("down-cmd").textContent = APPS[app].cmd;
        msg.classList.add("show");
      }
    }

    document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => {
      // Already open-aa irukkura tab-ai click panna, andha page reload aagum
      if (t.dataset.app === current && up[current]) {
        document.getElementById("frame-" + current).src = APPS[current].url;
        return;
      }
      show(t.dataset.app);
    }));
    document.getElementById("down-retry").addEventListener("click", () => show(current));

    // Refresh: Settings-la maathunadhu ellaa page-laiyum vara -> open aana ellaa tabs-um reload
    document.getElementById("refreshAll").addEventListener("click", (e) => {
      const b = e.currentTarget;
      b.classList.remove("spin"); void b.offsetWidth; b.classList.add("spin");
      Object.keys(APPS).forEach(app => {
        const f = document.getElementById("frame-" + app);
        if (!f || !f.getAttribute("src")) return;
        try { f.contentWindow.location.reload(); }      // same page-ai reload (Settings tab apdiye irukkum)
        catch (err) { f.src = APPS[app].url; }           // vera app (port) -> adhoda page thirumba
      });
      NAMES.forEach(refreshState);
    });

    // User name click panna thaan Log out menu varum
    const userMenu = document.getElementById("user-menu");
    const whoBtn = document.getElementById("who");
    function setMenu(open) {
      userMenu.classList.toggle("open", open);
      whoBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }
    whoBtn.addEventListener("click", e => { e.stopPropagation(); setMenu(!userMenu.classList.contains("open")); });
    document.addEventListener("click", e => { if (!userMenu.contains(e.target)) setMenu(false); });
    document.addEventListener("keydown", e => { if (e.key === "Escape") setMenu(false); });
    window.addEventListener("blur", () => setMenu(false));   // iframe-kulla click panna close aagum

    show("checkin");   // eppo open pannaalum Web Checkin page-la start
    NAMES.forEach(a => { if (a !== current) refreshState(a); });
    setInterval(() => NAMES.forEach(refreshState), 15000);

    // Phone-la "Install app" / "Add to Home screen" varradhukku (PWA) - service worker
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {});
  </script>
__ASSISTANT__
</body>
</html>"""


@app.route("/favicon.svg")
@app.route("/favicon.ico")
def favicon():   # TeSePr icon (from the logo)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "icons", "favicon-64.png"), "rb") as f:
        resp = Response(f.read(), mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ---- Phone-la app maadhiri install panna (PWA): manifest + service worker ----
MANIFEST = {
    "name": "TeSePr",
    "short_name": "TeSePr",
    "description": "Web Checkin, Boarding Pass, WhatsApp Sender and Flown in one place.",
    "id": "/",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "theme_color": "#4f46e5",
    "background_color": "#f4f6fb",
    "icons": [
        {"src": "/static/icons/icon-192.png?v=7", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/icon-512.png?v=7", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/maskable-512.png?v=7", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}

# Install-kku mattum: network-first, edhaiyum cache pannadhu (API / data eppovum live).
# Server off-aa irundhaa mattum oru chinna "offline" page kaattum.
SERVICE_WORKER = """// TeSePr service worker: only makes the portal installable. No data caching.
const OFFLINE = `<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>TeSePr</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;box-sizing:border-box;background:var(--c-f4f6fb, #f4f6fb);
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--c-0f172a, #0f172a);text-align:center}
p{color:var(--c-64748b, #64748b);line-height:1.5}button{padding:12px 22px;border:0;border-radius:12px;color:#fff;font:700 1rem system-ui;
background:linear-gradient(135deg,#4f46e5,#6366f1 45%,#0ea5e9)}</style></head><body><div>
<h2>TeSePr is not reachable</h2><p>Check that this phone is on the office Wi-Fi and the TeSePr computer is on.</p>
<button onclick="location.reload()">Try again</button></div></body></html>`;
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;          // API, images, scripts: browser handles normally
  e.respondWith(fetch(e.request).catch(() =>
    new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
});
"""


@app.route("/manifest.webmanifest")
def manifest():
    resp = Response(json.dumps(MANIFEST), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.route("/sw.js")
def service_worker():
    resp = Response(SERVICE_WORKER, mimetype="text/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/")
def portal():
    user = session.get("user", "")
    public = "null"
    if public_access.is_remote(request):   # internet-la irundhu: tabs-kku public address + login token
        public = json.dumps({**public_access.urls(), "t": public_access.make_token(user)})
    html = (PAGE.replace("__PUBLIC__", public)
                .replace("__BP_PORT__", str(BP_PORT))
                .replace("__WA_PORT__", str(WHATSAPP_PORT))
                .replace("__FL_PORT__", str(FLOWN_PORT))
                .replace("__USER__", escape(user))
                .replace("__INITIAL__", escape(user[:1].upper() or "?"))
                .replace("__PWA_HEAD__", auth.PWA_HEAD)
                .replace("__ASSISTANT__", assistant.WIDGET.replace("__CSRF__", escape(session.get("csrf", "")))))
    return Response(html, mimetype="text/html")


if __name__ == "__main__":
    print(f"TeSePr  ->  http://127.0.0.1:{PORTAL_PORT}")
    app.run(host="0.0.0.0", port=PORTAL_PORT, debug=False)
