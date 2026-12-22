"""
TeSePr Assistant - right side bottom-la chat button.

  * Claude API key irundhaa (ANTHROPIC_API_KEY, illa `ant auth login`), Claude Opus 5.5 short, simple
    English-la answer pannum.
  * Key illa / internet illa-naa, keela irukkura FAQ-la irundhu best match answer kudukkum (offline).

portal.py:  assistant.init_app(app)   +   PAGE-la  __ASSISTANT__  placeholder.
"""
import os
import re

from flask import jsonify, request

MODEL = "claude-opus-5-5"
MAX_HISTORY = 10          # last 10 messages mattum Claude-kku anuppurom
MAX_QUESTION = 1000       # characters

# ------------------------------------------------------------------ Knowledge ----
# Claude-kkum offline FAQ-kkum idhu dhaan source. App maarinaa inga update pannunga.
KNOWLEDGE = """
TeSePr is one web page (http://127.0.0.1:8000) with tabs for four tools: Web Checkin, Boarding Pass,
WhatsApp Sender and Flown, plus Settings. You log in first. A green dot on a tab means that tool is running,
a red dot means it is not running.

START / STOP
- Start everything: double-click run_all.bat, or run: python D:\\Projects\\BP_Portal\\backend\\run_all.py
- The first start takes a few minutes (it installs packages). The browser opens by itself.
- Stop everything: press Ctrl+C in that black window, or close it.
- "App is not running" on a tab: start run_all.bat again, then click Retry.

WEB CHECKIN tab (IndiGo web check-in)
- Bulk Upload: upload an Excel with PNR, Last Name, Sector, Phone Number, Email ID. Use "Download sample Excel".
- Single Upload: type PNR, Last Name, Sector, Phone (10 digits) and Email.
- Sector is airport codes like BLR-HYD (BLR HYD, blr to hyd also work). BLR alone = journey from BLR.
  Empty sector = first open journey.
- Statuses: Web Checkin Available, Opens <date time> (check-in not open yet), Checkin Closed,
  Already Checked In, Sector Not Found, Phone / Email Missing, Failed / Check Manually.
- When check-in is open, the app ticks passengers, clicks Check-in, Next on Add-ons and Seat Selection,
  fills phone and email, ticks the boxes and clicks Agree and Continue. The Chrome window stays open so
  you can finish. Keep the app running while you use it.
- Web Checkin runs 1 Chrome at a time.

BOARDING PASS tab (download boarding pass PDFs)
- Excel columns: PNR, Last Name, optional Sector. Or use Single Upload.
- Click Start Auto Download and keep Chrome open.
- Statuses: Queued, Opening booking, Downloading, Saved, Already Downloaded,
  Not Available Boarding Pass (check-in not done yet), Failed (reason shown under it).
- PDFs are saved to Google Drive: My Drive\\IndiGo Boarding Pass. File name: <Full Name>_<PNR>_<From airport>.pdf
- Uploading the same Excel again only downloads what is missing.
- PNR must be 6 letters or digits. Last name is required.
- Runs 2 Chromes at a time. A failed booking is tried 3 times.
- "Action needed": type PNR and last name in the open Chrome window within 2 minutes.

WHATSAPP SENDER tab (send boarding pass on WhatsApp)
- Send Message page: upload the Excel (First Name, Last Name, Phone Number, SPNR or PNR) and the PDFs.
- PDF name must be SPNR_LAST5DIGITS.pdf, for example AB12CD_43210.pdf (last 5 digits of the phone).
- A passenger gets a message only when SPNR and the last 5 phone digits match a PDF.
- Already sent PDFs are never sent again, so re-uploading the same Excel is safe.
- History page shows every message and whether it worked. Dashboard shows the totals.
- If WhatsApp cannot get the PDF, the row shows Failed with the reason.

FLOWN tab (did the passenger fly?)
- Single check: PNR + Last Name. Bulk check: upload any Excel; PNR and Last Name columns are found automatically.
- Download Excel gives the result of one job. Every passenger result is also kept in Records. Stopped or failed rows show Retry next to the reason.

SETTINGS (gear button, top right)
- Automatic Time Setup: turn automatic work on or off for each tool and set the times:
  Web Checkin starts N minutes after check-in opens and checks again every N minutes;
  Boarding Pass checks again every N minutes and stops after N tries;
  WhatsApp sends N minutes after the boarding pass is downloaded;
  Flown checks N minutes after departure, tries again after N minutes, stops after N tries.
  Click Save. The tools use new times within a minute.
- Records: every uploaded file and how far its passengers got. Click Failed to see why. You can edit or delete.
- Activity: what the automatic timers did, newest first.
- Change password (at least the shown number of characters). Users: add or remove people who can log in.
- Log out: click your name at the top right, then Log out.

COMMON PROBLEMS
- Chrome closes or does not open: close extra Chrome windows, then try again. Chrome must be installed.
- Antivirus blocks chromedriver: it lives in C:\\BoardingPassDriver; allow that folder in the antivirus.
- Files not in Google Drive: Google Drive for Desktop must be running and signed in.
- Page looks old or stuck: click the same tab again to reload it.
- Database error: check that SQL Server is running and reachable.
"""

SYSTEM_PROMPT = f"""You are the TeSePr Assistant, a helper inside the TeSePr portal used by a travel agency team.
Answer questions about how to use TeSePr, using only the facts below.

How to answer:
- Very short: 1 to 4 short lines. Use simple, everyday English that a new staff member understands.
- For steps, use a short numbered list. Name the exact tab and button.
- No technical words unless the user asks. No long explanations.
- If the facts below do not cover the question, say you are not sure and suggest asking the admin.
- The user may write in Tamil or Tanglish. Understand it, but reply in simple English.

Facts about TeSePr:
{KNOWLEDGE}"""

# ------------------------------------------------------------ Offline FAQ ----
# (keywords, answer) - Claude illaadha podhu idhu use aagum.
FAQ = [
    (("start", "run", "open portal", "launch", "begin"),
     "1. Double-click run_all.bat\n2. Wait. The browser opens by itself.\nFirst time takes a few minutes."),
    (("stop", "close app", "shut", "exit"),
     "Press Ctrl+C in the black run_all window, or just close that window."),
    (("not running", "red dot", "retry", "down"),
     "That tool is off. Start run_all.bat again, then click Retry on the tab."),
    (("web checkin", "check in", "checkin", "check-in"),
     "1. Open Web Checkin tab.\n2. Bulk Upload (Excel) or Single Upload.\n3. Give PNR, Last Name, Sector, Phone, Email.\nThe app does the check-in and leaves Chrome open for you."),
    (("opens", "not open", "later"),
     "\"Opens ...\" means IndiGo check-in is not open yet. Automatic mode checks again by itself (see Settings)."),
    (("sector", "blr", "route"),
     "Sector is airport codes like BLR-HYD. BLR alone means the trip from BLR. Leave empty for all trips."),
    (("boarding pass", "download", "bp", "pdf"),
     "1. Open Boarding Pass tab.\n2. Upload Excel (PNR, Last Name) or use Single Upload.\n3. Click Start Auto Download.\nPDFs go to My Drive\\IndiGo Boarding Pass."),
    (("not available",),
     "Not Available means IndiGo has no boarding pass yet. Usually web check-in is not done. Do check-in first."),
    (("where", "saved", "folder", "drive", "file name"),
     "PDFs are saved in Google Drive: My Drive\\IndiGo Boarding Pass.\nName: Full Name_PNR_From.pdf"),
    (("excel", "sample", "column", "format", "template"),
     "Click \"Download sample Excel\" on the tab. Fill the same columns and upload it."),
    (("whatsapp", "send message", "waas"),
     "1. Open WhatsApp Sender tab, Send Message.\n2. Upload Excel and PDFs.\n3. PDF name: SPNR_LAST5DIGITS.pdf\n4. Check the matched list, then send."),
    (("duplicate", "twice", "again", "resend"),
     "No worry. Already sent or downloaded items are skipped when you upload the same Excel again."),
    (("history", "sent list", "delivered"),
     "WhatsApp Sender tab, then History. It shows every message and if it worked."),
    (("flown", "fly", "flew", "travelled"),
     "1. Open Flown tab.\n2. Type PNR + Last Name, or upload an Excel.\n3. Download Excel for results. All results are also in Records."),
    (("automatic", "auto", "timer", "time setup", "schedule"),
     "Settings, Automatic Time Setup. Turn each tool on or off, set the minutes, click Save."),
    (("record", "failed reason", "why failed", "edit record"),
     "Settings, Records. Click Failed to see the reason. You can edit or delete a record there."),
    (("activity", "log"),
     "Settings, Activity shows what the automatic timers did, newest first."),
    (("password",),
     "Settings, Change password. Type the old one, then the new one twice, and save."),
    (("user", "add user", "login access", "new staff"),
     "Settings, Users. Use Add user to give someone a login. Delete removes access."),
    (("logout", "log out", "sign out"),
     "Click your name at the top right, then Log out."),
    (("failed", "error", "problem", "not working"),
     "1. Read the reason under Failed.\n2. Check PNR and Last Name.\n3. Try again. If it still fails, check Settings, Records or tell the admin."),
    (("chrome", "browser", "driver", "antivirus"),
     "Close extra Chrome windows and try again. If antivirus blocks it, allow C:\\BoardingPassDriver."),
    (("action needed",),
     "Type the PNR and Last Name in the open Chrome window within 2 minutes. The run then continues."),
    (("hi", "hello", "hey", "vanakkam"),
     "Hi! Ask me anything about Web Checkin, Boarding Pass, WhatsApp, Flown or Settings."),
]

FALLBACK = ("Sorry, I am not sure about that.\nTry asking about Web Checkin, Boarding Pass, WhatsApp, "
            "Flown or Settings, or ask your admin.")


def _faq_answer(question: str) -> str:
    q = " " + re.sub(r"[^a-z0-9 ]+", " ", question.lower()) + " "
    best, score = None, 0
    for keys, answer in FAQ:
        s = sum(len(k) for k in keys if f" {k} " in q or (len(k) > 4 and k in q))
        if s > score:
            best, score = answer, s
    return best or FALLBACK


# ------------------------------------------------------------- Claude API ----
KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "claude_api_key.txt")
_client = None
_warned = False


def _get_client():
    """Anthropic client. Key: ANTHROPIC_API_KEY env, illa claude_api_key.txt, illa `ant auth login`.
    Package illa-naa None."""
    global _client
    if _client is None:
        try:
            import anthropic
        except ImportError:
            _client = False
            return None
        key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key and os.path.isfile(KEY_FILE):
            with open(KEY_FILE, encoding="utf-8") as f:
                key = f.read().strip()
        # Chat-la user wait pannuvaanga: 15 sec-kulla varalana FAQ answer (retry illa)
        _client = anthropic.Anthropic(api_key=key or None, timeout=anthropic.Timeout(15.0, connect=5.0), max_retries=0)
    return _client or None


def _offline(reason: str):
    global _warned
    if not _warned:
        print(f"[Assistant] {reason} - using the built-in answers.")
        _warned = True
    return None


def _claude_answer(history: list, tab: str):
    client = _get_client()
    if not client:
        return None
    import anthropic

    messages = list(history)
    if tab:
        messages.append({"role": "system", "content": f"The user is now on the {tab} tab."})
    params = dict(
        model=MODEL,
        max_tokens=2000,
        output_config={"effort": "low"},          # short chat answers - low effort is enough
        system=[{"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        messages=messages,
    )
    try:
        # Safety classifier decline aanaa, server vera model-la thirumba try pannum
        resp = client.beta.messages.create(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **params)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return _offline("Claude API key is wrong")
    except anthropic.APIConnectionError:
        return None                             # internet illa
    except anthropic.APIStatusError as e:
        print(f"[Assistant] Claude API error {e.status_code}: {e.message}")
        return None
    except TypeError:                           # key / login edhuvum illa
        return _offline("No Claude API key (set ANTHROPIC_API_KEY or put it in claude_api_key.txt)")

    if resp.stop_reason == "refusal":
        return "Sorry, I can't help with that. Please ask about using TeSePr."
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return text or None


def _clean_history(raw) -> list:
    """Browser-la irundhu vandha history-ai check pannum: user/assistant maari maari, user-la mudiyanum."""
    out = []
    for m in (raw or [])[-MAX_HISTORY:]:
        if not isinstance(m, dict):
            continue
        role, text = m.get("role"), str(m.get("content", "")).strip()[:MAX_QUESTION]
        if role not in ("user", "assistant") or not text:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + text
        else:
            out.append({"role": role, "content": text})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out if out and out[-1]["role"] == "user" else []


def init_app(app) -> None:
    @app.post("/api/assistant")
    def assistant_api():
        data = request.get_json(silent=True) or {}
        history = _clean_history(data.get("messages"))
        if not history:
            return jsonify(answer="Please type a question.", source="none")
        tab = str(data.get("tab", ""))[:40]
        answer = _claude_answer(history, tab)
        if answer:
            return jsonify(answer=answer, source="ai")
        return jsonify(answer=_faq_answer(history[-1]["content"]), source="faq")


# ---------------------------------------------------------------- Widget ----
# portal.py PAGE-la </body>-kku munnaadi podurom. Portal theme variables (--grad, --line...) use pannum.
WIDGET = r"""
<style>
  .ai-fab { position: fixed; right: 18px; bottom: calc(var(--ai-lift, 0px) + 16px); z-index: 50; width: 68px; height: 68px; border-radius: 50%;
            border: 3px solid #fff; padding: 0; cursor: pointer; background: var(--grad); color: #fff; display: grid; place-items: center;
            box-shadow: 0 12px 30px rgba(79, 70, 229, .55), 0 0 0 1px rgba(79, 70, 229, .25); transition: transform .2s ease; }
  .ai-fab:hover { transform: translateY(-3px) scale(1.06); }
  .ai-fab svg { width: 28px; height: 28px; }
  .ai-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
  .ai-fab .ai-bot { width: 54px; height: 54px; overflow: visible; filter: drop-shadow(0 4px 6px rgba(15, 18, 60, .45));
                    animation: ai-float 3.2s ease-in-out infinite; }
  .ai-bot .ai-tilt { transform-box: fill-box; transform-origin: 50% 90%; transition: transform .3s ease; }
  .ai-fab:hover .ai-tilt { transform: rotate(-9deg) scale(1.05); }
  .ai-bot .ai-eye { transform-box: fill-box; transform-origin: center; animation: ai-blink 4.6s infinite; }
  .ai-bot .ai-ball { animation: ai-glow 1.8s ease-in-out infinite alternate; }
  @keyframes ai-float { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }
  @keyframes ai-blink { 0%, 90%, 100% { transform: scaleY(1); } 94% { transform: scaleY(.12); } }
  @keyframes ai-glow { from { opacity: .75; } to { opacity: 1; } }
  .ai-open .ai-fab { width: 58px; height: 58px; right: 22px; bottom: calc(var(--ai-lift, 0px) + 22px); background: var(--grad);
                     box-shadow: 0 10px 28px rgba(79, 70, 229, .4); }
  .ai-fab .ai-floor { display: none; }
  .ai-head .ic .ai-bot { width: 34px; height: 34px; }
  @media (prefers-reduced-motion: reduce) { .ai-fab .ai-bot, .ai-bot .ai-eye, .ai-bot .ai-ball { animation: none; } }
  .ai-fab .x { display: none; }
  .ai-open .ai-fab .x { display: block; }
  .ai-open .ai-fab .chat { display: none; }
  .ai-fab::after { content: ""; position: absolute; inset: -7px; border-radius: 50%; border: 2px solid rgba(99, 102, 241, .45);
                   animation: ai-pulse 2.4s ease-out infinite; }
  .ai-open .ai-fab::after, .ai-seen .ai-fab::after { display: none; }
  @keyframes ai-pulse { from { transform: scale(.9); opacity: 1; } to { transform: scale(1.35); opacity: 0; } }

  .ai-panel { position: fixed; right: 22px; bottom: calc(var(--ai-lift, 0px) + 92px); z-index: 50; width: 370px; max-width: calc(100vw - 32px);
              height: 540px; max-height: calc(100vh - 120px); display: flex; flex-direction: column; overflow: hidden;
              background: var(--card, #fff); border: 1px solid var(--line); border-radius: 20px;
              box-shadow: 0 24px 60px rgba(15, 23, 42, .22); opacity: 0; transform: translateY(12px) scale(.98);
              pointer-events: none; transition: .2s ease; }
  .ai-open .ai-panel { opacity: 1; transform: none; pointer-events: auto; }
  .ai-head { display: flex; align-items: center; gap: 10px; padding: 14px 16px; color: #fff; background: var(--grad); }
  .ai-head .ic { width: 36px; height: 36px; border-radius: 11px; background: rgba(255, 255, 255, .2); display: grid; place-items: center; }
  .ai-head .ic svg { width: 20px; height: 20px; }
  .ai-head b { display: block; font-size: .95rem; }
  .ai-head small { font-size: .74rem; opacity: .85; }
  .ai-head button { margin-left: auto; border: 0; background: rgba(255, 255, 255, .18); color: #fff; border-radius: 9px;
                    padding: 6px 10px; font: 700 .74rem var(--font); cursor: pointer; }
  .ai-head button:hover { background: rgba(255, 255, 255, .3); }

  .ai-body { flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px; background: var(--soft); }
  .ai-msg { max-width: 85%; padding: 10px 13px; border-radius: 14px; font-size: .86rem; line-height: 1.45;
            white-space: pre-wrap; word-wrap: break-word; }
  .ai-msg.bot { align-self: flex-start; background: var(--card, #fff); border: 1px solid var(--line); border-bottom-left-radius: 4px; }
  .ai-msg.me { align-self: flex-end; color: #fff; background: var(--grad); border-bottom-right-radius: 4px; }
  .ai-typing { display: inline-flex; gap: 4px; }
  .ai-typing i { width: 6px; height: 6px; border-radius: 50%; background: var(--c-a5b4fc, #a5b4fc); animation: ai-dot 1s infinite; }
  .ai-typing i:nth-child(2) { animation-delay: .15s; } .ai-typing i:nth-child(3) { animation-delay: .3s; }
  @keyframes ai-dot { 0%, 80%, 100% { opacity: .3; transform: translateY(0); } 40% { opacity: 1; transform: translateY(-3px); } }

  .ai-chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .ai-chips button { border: 1px solid var(--c-c7d2fe, #c7d2fe); background: var(--c-eef0ff, #eef0ff); color: var(--accent); border-radius: 999px;
                     padding: 6px 11px; font: 600 .76rem var(--font); cursor: pointer; }
  .ai-chips button:hover { background: var(--c-e0e7ff, #e0e7ff); }

  .ai-form { display: flex; gap: 8px; padding: 12px; border-top: 1px solid var(--line); background: var(--card, #fff); }
  .ai-form input { flex: 1; min-width: 0; border: 1px solid var(--line); border-radius: 12px; padding: 10px 12px;
                   font: 500 .88rem var(--font); outline: none; }
  .ai-form input:focus { border-color: var(--c-a5b4fc, #a5b4fc); box-shadow: 0 0 0 3px rgba(99, 102, 241, .15); }
  .ai-form button { width: 42px; border: 0; border-radius: 12px; background: var(--grad); color: #fff; cursor: pointer;
                    display: grid; place-items: center; }
  .ai-form button:disabled { opacity: .5; cursor: default; }
  .ai-form button svg { width: 18px; height: 18px; }

  /* Phone: chinna button (bottom tab bar-ku mela), chat almost full screen */
  @media (max-width: 640px) {
    .ai-fab { right: 10px; bottom: calc(var(--ai-lift, 0px) + 8px); width: 56px; height: 56px; }
    .ai-fab .ai-bot { width: 44px; height: 44px; }
    .ai-open .ai-fab { width: 46px; height: 46px; right: 12px; bottom: calc(var(--ai-lift, 0px) + 12px); }
    .ai-fab svg { width: 23px; height: 23px; }
    .ai-fab::after { inset: -6px; }
    .ai-panel { left: 8px; right: 8px; top: 8px; bottom: calc(var(--ai-lift, 0px) + 66px); width: auto; max-width: none;
                height: auto; max-height: none; border-radius: 18px; }
    .ai-head { padding: 12px 14px; }
    .ai-head button { padding: 8px 12px; }
    .ai-body { padding: 12px; }
    .ai-msg { max-width: 90%; font-size: .9rem; }
    .ai-chips button { padding: 8px 12px; font-size: .8rem; }
    .ai-form { padding: 10px; }
    .ai-form input { font-size: 16px; padding: 11px 12px; }   /* iPhone zoom aagaadhu */
    .ai-form button { width: 46px; }
  }
</style>

<div id="ai">
  <svg class="ai-defs" width="0" height="0" aria-hidden="true" focusable="false"><defs>
    <radialGradient id="aiHead" cx="35%" cy="28%" r="80%"><stop offset="0" stop-color="#ffffff"/><stop offset=".55" stop-color="#e4e8f7"/><stop offset="1" stop-color="#a9b3d9"/></radialGradient>
    <linearGradient id="aiVisor" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#262d63"/><stop offset="1" stop-color="#0a0e29"/></linearGradient>
    <linearGradient id="aiEar" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#818cf8"/><stop offset="1" stop-color="#4338ca"/></linearGradient>
    <radialGradient id="aiBall" cx="35%" cy="30%" r="75%"><stop offset="0" stop-color="#e0fbff"/><stop offset=".45" stop-color="#22d3ee"/><stop offset="1" stop-color="#0369a1"/></radialGradient>
    <linearGradient id="aiNeck" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#7c86b8"/><stop offset=".5" stop-color="#c9cfea"/><stop offset="1" stop-color="#7c86b8"/></linearGradient>
    <filter id="aiGlow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="1.6" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
  </defs></svg>
  <div class="ai-panel" role="dialog" aria-label="AI Assistant">
    <div class="ai-head">
      <div class="ic"><svg class="ai-bot" viewBox="0 0 64 64" aria-hidden="true">
      <ellipse class="ai-floor" cx="32" cy="60.5" rx="15" ry="2.6" fill="#1e1b4b" opacity=".22"/>
      <g class="ai-tilt">
        <rect x="30.6" y="7" width="2.8" height="8" rx="1.4" fill="url(#aiNeck)"/>
        <circle class="ai-ball" cx="32" cy="6.5" r="4.2" fill="url(#aiBall)" filter="url(#aiGlow)"/>
        <rect x="5" y="25" width="9" height="15" rx="4.5" fill="url(#aiEar)"/>
        <rect x="50" y="25" width="9" height="15" rx="4.5" fill="url(#aiEar)"/>
        <rect x="11" y="13" width="42" height="40" rx="15" fill="url(#aiHead)" stroke="#c7cdf5" stroke-width=".8"/>
        <ellipse cx="25" cy="18.5" rx="10" ry="3.2" fill="#fff" opacity=".85"/>
        <rect x="16" y="22" width="32" height="21" rx="10" fill="url(#aiVisor)"/>
        <path d="M20 26.5c2.5-2.4 7-3 11-3" stroke="#fff" stroke-opacity=".28" stroke-width="1.6" fill="none" stroke-linecap="round"/>
        <g filter="url(#aiGlow)" fill="#67e8f9">
          <rect class="ai-eye" x="21.6" y="28" width="6.4" height="8" rx="3.2"/>
          <rect class="ai-eye" x="36" y="28" width="6.4" height="8" rx="3.2"/>
        </g>
        <path d="M28.5 39c2.2 1.5 4.8 1.5 7 0" stroke="#67e8f9" stroke-width="1.6" fill="none" stroke-linecap="round" opacity=".9"/>
        <circle cx="19.5" cy="46.5" r="2" fill="#f9a8d4" opacity=".55"/>
        <circle cx="44.5" cy="46.5" r="2" fill="#f9a8d4" opacity=".55"/>
      </g>
    </svg></div>
      <div><b>AI Assistant</b><small>Ask me how to use any tab</small></div>
      <button type="button" id="ai-clear" title="Start a new chat">New chat</button>
    </div>
    <div class="ai-body" id="ai-body"></div>
    <form class="ai-form" id="ai-form" autocomplete="off">
      <input id="ai-input" maxlength="1000" placeholder="Type your question..." aria-label="Your question">
      <button type="submit" id="ai-send" title="Send"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4z"/></svg></button>
    </form>
  </div>
  <button type="button" class="ai-fab" id="ai-fab" title="Ask the AI Assistant" aria-label="Open assistant">
    <svg class="chat ai-bot" viewBox="0 0 64 64" aria-hidden="true">
      <ellipse class="ai-floor" cx="32" cy="60.5" rx="15" ry="2.6" fill="#1e1b4b" opacity=".22"/>
      <g class="ai-tilt">
        <rect x="30.6" y="7" width="2.8" height="8" rx="1.4" fill="url(#aiNeck)"/>
        <circle class="ai-ball" cx="32" cy="6.5" r="4.2" fill="url(#aiBall)" filter="url(#aiGlow)"/>
        <rect x="5" y="25" width="9" height="15" rx="4.5" fill="url(#aiEar)"/>
        <rect x="50" y="25" width="9" height="15" rx="4.5" fill="url(#aiEar)"/>
        <rect x="11" y="13" width="42" height="40" rx="15" fill="url(#aiHead)" stroke="#c7cdf5" stroke-width=".8"/>
        <ellipse cx="25" cy="18.5" rx="10" ry="3.2" fill="#fff" opacity=".85"/>
        <rect x="16" y="22" width="32" height="21" rx="10" fill="url(#aiVisor)"/>
        <path d="M20 26.5c2.5-2.4 7-3 11-3" stroke="#fff" stroke-opacity=".28" stroke-width="1.6" fill="none" stroke-linecap="round"/>
        <g filter="url(#aiGlow)" fill="#67e8f9">
          <rect class="ai-eye" x="21.6" y="28" width="6.4" height="8" rx="3.2"/>
          <rect class="ai-eye" x="36" y="28" width="6.4" height="8" rx="3.2"/>
        </g>
        <path d="M28.5 39c2.2 1.5 4.8 1.5 7 0" stroke="#67e8f9" stroke-width="1.6" fill="none" stroke-linecap="round" opacity=".9"/>
        <circle cx="19.5" cy="46.5" r="2" fill="#f9a8d4" opacity=".55"/>
        <circle cx="44.5" cy="46.5" r="2" fill="#f9a8d4" opacity=".55"/>
      </g>
    </svg>
    <svg class="x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>
  </button>
</div>

<script>
(() => {
  const root = document.getElementById("ai"), body = document.getElementById("ai-body");
  const form = document.getElementById("ai-form"), input = document.getElementById("ai-input");
  const send = document.getElementById("ai-send");
  const KEY = "aeropass-ai-chat";
  const HELLO = "Hi! I am the TeSePr Assistant.\nAsk me anything about using this portal.";
  const CHIPS = {
    checkin:  ["How do I do web check-in?", "What does \"Opens\" mean?", "Sector format?"],
    bp:       ["How do I download boarding passes?", "Where are PDFs saved?", "What is Not Available?"],
    whatsapp: ["How do I send on WhatsApp?", "PDF name format?", "Will it send twice?"],
    flown:    ["How do I check flown?", "How do I retry a stopped check?"],
    settings: ["How do I set automatic times?", "How do I add a user?", "Why did a record fail?"],
  };
  let chat = [];
  try { chat = JSON.parse(sessionStorage.getItem(KEY) || "[]"); } catch (e) { chat = []; }
  try { if (localStorage.getItem(KEY + "-seen")) document.body.classList.add("ai-seen"); } catch (e) {}

  const tab = () => (location.hash || "#checkin").slice(1);
  const save = () => { try { sessionStorage.setItem(KEY, JSON.stringify(chat.slice(-30))); } catch (e) {} };

  function bubble(role, text) {
    const d = document.createElement("div");
    d.className = "ai-msg " + (role === "user" ? "me" : "bot");
    d.textContent = text;
    body.appendChild(d);
    body.scrollTop = body.scrollHeight;
    return d;
  }
  function chips() {
    body.querySelectorAll(".ai-chips").forEach(c => c.remove());
    const box = document.createElement("div");
    box.className = "ai-chips";
    (CHIPS[tab()] || CHIPS.checkin).forEach(q => {
      const b = document.createElement("button");
      b.type = "button"; b.textContent = q;
      b.onclick = () => ask(q);
      box.appendChild(b);
    });
    body.appendChild(box);
    body.scrollTop = body.scrollHeight;
  }
  function render() {
    body.innerHTML = "";
    bubble("assistant", HELLO);
    chat.forEach(m => bubble(m.role, m.content));
    if (!chat.length) chips();
  }

  async function ask(q) {
    q = (q || "").trim();
    if (!q || send.disabled) return;
    body.querySelectorAll(".ai-chips").forEach(c => c.remove());
    chat.push({ role: "user", content: q });
    bubble("user", q);
    input.value = "";
    send.disabled = true;
    const wait = bubble("assistant", "");
    wait.innerHTML = '<span class="ai-typing"><i></i><i></i><i></i></span>';
    let answer;
    try {
      const ctl = new AbortController(), stop = setTimeout(() => ctl.abort(), 25000);   // 25 sec-kku mela wait illa
      const r = await fetch("/api/assistant", {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRF": "__CSRF__" }, signal: ctl.signal,
        body: JSON.stringify({ messages: chat, tab: (typeof APPS !== "undefined" && APPS[tab()] ? APPS[tab()].name : tab()) }),
      });
      clearTimeout(stop);
      if (r.redirected || r.status === 401) { location.href = "/login"; return; }
      answer = (await r.json()).answer;
    } catch (e) {
      answer = e && e.name === "AbortError"
        ? "Sorry, that took too long. Please try again in a moment."
        : "Sorry, I could not connect. Check that TeSePr is running and try again.";
    }
    wait.textContent = answer;
    chat.push({ role: "assistant", content: answer });
    save();
    send.disabled = false;
    input.focus();
    body.scrollTop = body.scrollHeight;
  }

  function toggle(open) {
    root.parentElement.classList.toggle("ai-open", open);
    if (open) {
      document.body.classList.add("ai-seen");
      try { localStorage.setItem(KEY + "-seen", "1"); } catch (e) {}
      if (!chat.length) chips();
      setTimeout(() => input.focus(), 150);
    }
  }
  document.getElementById("ai-fab").onclick = () => toggle(!document.body.classList.contains("ai-open"));
  document.getElementById("ai-clear").onclick = () => { chat = []; save(); render(); input.focus(); };
  form.onsubmit = e => { e.preventDefault(); ask(input.value); };
  document.addEventListener("keydown", e => { if (e.key === "Escape") toggle(false); });
  window.addEventListener("hashchange", () => { if (!chat.length) chips(); });
  render();
})();
</script>
"""
