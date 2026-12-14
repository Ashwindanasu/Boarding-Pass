"""
TeSePr theme: Light / Dark (Settings -> 7. Theme).

Ellaa app-um (portal, Web Checkin / Boarding Pass, WhatsApp Sender, Flown) idhai use pannum:
    import theme; theme.install(app)
HTML page-oda <head>-la data-theme + dark colours serthu anuppum. Settings-la maathinaa
ellaa tab-um udane maarum (postMessage), reload thevai illai.
"""
import re

# Light colour  ->  dark colour.  App CSS-la indha colours  var(--c-xxxxxx, #xxxxxx)-aa irukku,
# so light mode apdiye irukkum; dark mode-la mattum indha values varum.
DARK_MAP = {
    # page / card / soft backgrounds
    "f4f6fb": "#090c1a", "f8f9fd": "#151935", "fafaff": "#151935", "fafbff": "#151935", "f8fafc": "#151935",
    "f1f5f9": "#1a1f3d", "f3f4f6": "#1a1f3d", "eceff6": "#232a4d", "e5e8f1": "#232a4d", "e2e8f0": "#2a3256",
    "d3d8e6": "#2f3863", "cbd5e1": "#3a4370", "eef0ff": "#1e2350", "e0e7ff": "#262d63", "c7d2fe": "#3a4380",
    "c7cdf5": "#3a4380", "eef2ff": "#1e2350",
    # status tints
    "ecfdf5": "#0d2a22", "d1fae5": "#12392d", "a7f3d0": "#1d5a45", "047857": "#34d399", "059669": "#34d399",
    "065f46": "#6ee7b7",
    "fff1f3": "#3a1420", "ffe4e6": "#4a1828", "fecdd3": "#6b2234", "be123c": "#fb7185", "9f1239": "#fda4af",
    "fffbeb": "#33260c", "fef3c7": "#3d2e0d", "fde68a": "#6b4f12", "b45309": "#fbbf24", "d97706": "#fbbf24",
    "92400e": "#fcd34d",
    "eff6ff": "#13244a", "dbeafe": "#18306a", "bfdbfe": "#284a8a", "2563eb": "#60a5fa", "1d4ed8": "#93c5fd",
    "f3e8ff": "#2a1640", "e9d5ff": "#4b2a70", "6b2fa3": "#c084fc",
    # text
    "0f172a": "#e6e9f5", "111827": "#e6e9f5", "1e293b": "#dbe0f0", "334155": "#c3c9de", "475569": "#a9b1cc",
    "64748b": "#8e97b5", "94a3b8": "#6b7494", "b6bdcc": "#5a6283",
    "15803d": "#4ade80", "064e3b": "#6ee7b7", "78350f": "#fcd34d", "111b21": "#e6e9f5",
    # more light tints
    "c7cdf9": "#3a4380", "dcdfff": "#262d63", "e0f2fe": "#0f2a44", "dcfce7": "#0f3324", "a5b4fc": "#4b55a8",
    "fbfbfe": "#12162e", "e2e5ef": "#262d50", "f7f8ff": "#151935", "cfd5e3": "#2f3863", "fff1f2": "#3a1420",
    "f5f3ff": "#1e1a40", "f8f9ff": "#151935", "e8e9ff": "#232a5a", "dbe1ea": "#2a3256", "e0e4ff": "#262d63",
    "f3f5fa": "#151935", "ddd6fe": "#3b2f70", "a5abf5": "#4b55a8", "f0fdf4": "#0d2a1c", "bbf7d0": "#1d5a40",
    "fafbfc": "#12162e", "f0f2f4": "#1a1f3d", "f1f3f5": "#1a1f3d", "e4e7ea": "#262d50", "efeae2": "#12162e",
    "f0f2f5": "#1a1f3d",
}

DARK_CSS = """
html[data-theme="dark"] {
  color-scheme: dark;
  --bg: #090c1a; --card: #0f1226; --soft: #151935; --white: #0f1226; --bg-hover: #161b38;
  --line: #232a4d; --line-strong: #2f3863; --line2: #2f3863; --border: #232a4d; --border-strong: #2f3863;
  --text: #e6e9f5; --ink: #e6e9f5; --text-dark: #e6e9f5; --text-2: #c3c9de; --ink2: #c3c9de;
  --muted: #8e97b5; --mute: #8e97b5; --text-muted: #8e97b5; --faint: #6b7494;
  --accent: #818cf8; --pri: #818cf8; --primary: #818cf8; --brand: #818cf8;
  --accent-soft: #1e2350; --pri-soft: #1e2350; --primary-light: #1e2350;
  --ok-soft: #0d2a22; --okbg: #0d2a22; --ok-line: #1d5a45; --okline: #1d5a45;
  --err-soft: #3a1420; --badbg: #3a1420; --err-line: #6b2234; --badline: #6b2234; --bad: #fb7185;
  --warn-soft: #33260c; --warnbg: #33260c; --warn-line: #6b4f12; --warnline: #6b4f12; --warn: #fbbf24;
  --info-soft: #13244a; --infobg: #13244a; --info-line: #284a8a; --infoline: #284a8a; --info: #60a5fa;
  --shadow: 0 1px 2px rgba(0, 0, 0, .35), 0 8px 24px rgba(0, 0, 0, .35);
  --glass: rgba(15, 18, 38, .94);
__MAP__
}
html[data-theme="dark"] body { background-color: var(--bg); color: var(--text); }
html[data-theme="dark"] input, html[data-theme="dark"] select, html[data-theme="dark"] textarea {
  background-color: var(--card); color: var(--text); border-color: var(--line-strong);
}
html[data-theme="dark"] input::placeholder, html[data-theme="dark"] textarea::placeholder { color: #5a6283; }
html[data-theme="dark"] input[type=file]::file-selector-button { background: var(--soft); color: var(--text); border: 1px solid var(--line-strong); }
html[data-theme="dark"] .brandimg { content: url("/static/brand/tesepr-logo-dark.png?v=1"); }
html[data-theme="dark"] ::-webkit-scrollbar { width: 10px; height: 10px; }
html[data-theme="dark"] ::-webkit-scrollbar-thumb { background: #2f3863; border-radius: 10px; }
html[data-theme="dark"] ::-webkit-scrollbar-track { background: transparent; }
"""
DARK_CSS = DARK_CSS.replace("__MAP__", "\n".join(f"  --c-{k}: {v};" for k, v in DARK_MAP.items()))

SCRIPT = """<script>(function () {
  var d = document.documentElement;
  d.setAttribute("data-theme", "__THEME__");
  function frames(t) {
    document.querySelectorAll("iframe").forEach(function (f) {
      try { f.contentWindow.postMessage({ashTheme: t}, "*"); } catch (e) {}
    });
  }
  window.addEventListener("message", function (e) {
    var t = e.data && e.data.ashTheme;
    if (t !== "dark" && t !== "light") return;
    d.setAttribute("data-theme", t);
    frames(t);
  });
  document.addEventListener("DOMContentLoaded", function () {   // late-loading tabs get the current theme
    document.querySelectorAll("iframe").forEach(function (f) {
      f.addEventListener("load", function () {
        try { f.contentWindow.postMessage({ashTheme: d.getAttribute("data-theme")}, "*"); } catch (e) {}
      });
    });
  });
})();</script>"""


def current() -> str:
    try:
        import automation
        return "dark" if automation.settings().get("ui.theme") == "dark" else "light"
    except Exception:
        return "light"


def head_html(theme: str = None) -> str:
    theme = theme or current()
    return SCRIPT.replace("__THEME__", theme) + "<style>" + DARK_CSS + "</style>"


_HEAD = re.compile(r"<head[^>]*>", re.I)


def install(app) -> None:
    """Flask app-la ellaa HTML page-kkum theme serkkum."""
    @app.after_request
    def _add_theme(resp):
        try:
            if resp.mimetype == "text/html" and not resp.direct_passthrough:
                html = resp.get_data(as_text=True)
                if "data-ash-theme" not in html:
                    m = _HEAD.search(html)
                    if m:
                        html = html[:m.end()] + '<meta name="data-ash-theme">' + head_html() + html[m.end():]
                        resp.set_data(html)
        except Exception:
            pass
        return resp
