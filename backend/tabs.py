"""
Ore Chrome-la pala bookings ore neram (parallel) odura maadhiri "tab driver".
---------------------------------------------------------------------------
Selenium oru neram oru tab-kku mattum command anuppum. Adhanaala ovvoru booking-kkum
oru TabDriver: adhoda ovvoru command-um (click, type, find, script...) shared lock
eduthu, andha booking-oda tab-kku switch panni, command run pannum. Command-kku
naduvula irukkura waits (typing delay, page load wait, sleep) lock illaama nadakkum,
adhanaala 20 bookings-um parallel-ah munneerum.

Isolation (default): ovvoru booking-um tani browser context (incognito maadhiri tani
cookies / storage) - ore Chrome, aana tani window. Ore window-la normal tabs-ah
venum-naa SHARE_SESSION = True; aana appo ella tabs-um ore IndiGo login session-ah
share pannum (bookings mix aagura risk).

app.py-la irukkura functions ellam idha normal driver maadhiriye use pannalaam.
"""

import itertools
import json
import re
import threading
import time
import urllib.request

import websocket  # websocket-client (selenium kooda varum)
from selenium.webdriver.remote.webelement import WebElement

SHARE_SESSION = False  # True -> ore window-la tabs (shared cookies); False -> tani isolated window


class BrowserCDP:
    """Chrome-oda browser-level DevTools connection. Target.createBrowserContext maadhiri
    commands chromedriver (page session) vazhiya "Not allowed" -> inga direct-ah anuppurom."""

    def __init__(self, browser):
        caps = browser.capabilities.get("goog:chromeOptions", {})
        addr = caps.get("debuggerAddress") or getattr(getattr(browser, "options", None), "debugger_address", None)
        if not addr:
            raise RuntimeError("Chrome debugger address not found")
        with urllib.request.urlopen(f"http://{addr}/json/version", timeout=10) as r:
            ws_url = json.load(r)["webSocketDebuggerUrl"]
        self.ws = websocket.create_connection(ws_url, timeout=30, suppress_origin=True)
        self.ids = itertools.count(1)
        self.lock = threading.Lock()

    def send(self, method: str, params: dict | None = None) -> dict:
        with self.lock:
            msg_id = next(self.ids)
            self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
            while True:  # events-ah skip panni indha id-oda response
                msg = json.loads(self.ws.recv())
                if msg.get("id") == msg_id:
                    if "error" in msg:
                        raise RuntimeError(f"{method}: {msg['error'].get('message')}")
                    return msg.get("result", {})

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass


class BatchShared:
    """Ore Chrome-la odura ella tabs-um share pannuradhu."""

    def __init__(self, browser, download_dir: str):
        self.browser = browser
        self.lock = threading.RLock()        # WebDriver command lock (oru neram oru command)
        self.print_lock = threading.Lock()   # kiosk print (Save as PDF) oru neram oru tab mattum
        self.download_dir = download_dir     # kiosk print PDF ellam inga dhaan vizhum
        self.active = None                   # ippo Selenium endha tab-la irukku
        self.cdp = None if SHARE_SESSION else BrowserCDP(browser)
        self.single = False                  # True -> 1 booking, Chrome-oda main tab-laye (SingleTab)
        try:
            self.main_handle = browser.current_window_handle  # Chrome open aanadhum irukkura tab
        except Exception:
            self.main_handle = None

    def close(self):
        if self.cdp:
            self.cdp.close()

    def alive(self) -> bool:
        """Chrome session innum uyiroda irukkaa (crash / close aagala)."""
        try:
            return bool(self.browser.window_handles)
        except Exception:
            return False

    def replace_browser(self, browser) -> None:
        """Dead Chrome-ku badhila pudhu Chrome (retry-kku)."""
        self.close()
        self.browser = browser
        self.active = None
        self.cdp = None if SHARE_SESSION else BrowserCDP(browser)
        try:
            self.main_handle = browser.current_window_handle
        except Exception:
            self.main_handle = None


# Vera domain-la irundhaalum close panna koodaadhadhu (boarding pass PDF / print / download)
KEEP_URL_RE = re.compile(r"\.pdf(?:$|[?#])|boarding|bpass|print|download|/pdf", re.I)


class AdTabWatcher(threading.Thread):
    """Batch Chrome odumbodhu background-la ovvoru second-um advertisement tabs (goindigo.in
    illaadha http/https page) close pannum. Andha tab-kku switch aagaadhu; booking tabs
    (IndiGo / about:blank) thodaadhu. Booking steps naduvula (typing, page wait) vara ads-um udane close."""

    def __init__(self, shared: "BatchShared", interval: float = 1.0):
        super().__init__(daemon=True, name="ad-tab-watcher")
        self.shared, self.interval = shared, interval
        self.stop_event = threading.Event()

    def _targets(self) -> list:
        if self.shared.cdp:
            return self.shared.cdp.send("Target.getTargets").get("targetInfos", [])
        with self.shared.lock:
            return self.shared.browser.execute_cdp_cmd("Target.getTargets", {}).get("targetInfos", [])

    def _close(self, tid: str) -> None:
        if self.shared.cdp:
            self.shared.cdp.send("Target.closeTarget", {"targetId": tid})
        else:
            with self.shared.lock:
                self.shared.browser.execute_cdp_cmd("Target.closeTarget", {"targetId": tid})

    def run(self):
        import app  # runtime-la (tests patch panna is_indigo_url-um work aagum)
        while not self.stop_event.wait(self.interval):
            try:
                for t in self._targets():
                    url = t.get("url", "")
                    if t.get("type") != "page" or not re.match(r"https?://", url, re.I) or app.is_indigo_url(url):
                        continue
                    if KEEP_URL_RE.search(url):  # boarding pass PDF / print / download link -> thodaadhu
                        continue
                    try:
                        self._close(t["targetId"])
                        print(f"  Advertisement tab close pannen: {url[:80]}")
                    except Exception:
                        pass
            except Exception:
                pass  # Chrome close aagitu irundhaa / connection busy -> adutha round

    def stop(self):
        self.stop_event.set()


class SingleTab:
    """Batch-la 1 booking mattum -> tani window create pannaama Chrome-oda main tab-laye run
    (screen-la ore tab mattum). Normal WebDriver maadhiri use pannalaam.
    quit() Chrome-ai close pannaadhu: matha tabs close + IndiGo cookies / storage clear
    (adutha attempt pudhu session-aa start aagum)."""

    def __init__(self, shared: "BatchShared", download_dir: str | None = None):
        b = shared.browser
        object.__setattr__(self, "_b", b)
        object.__setattr__(self, "batch_mode", True)
        object.__setattr__(self, "print_lock", shared.print_lock)
        object.__setattr__(self, "shared_download_dir", shared.download_dir)  # kiosk print PDF inga vizhum
        object.__setattr__(self, "main", shared.main_handle)
        object.__setattr__(self, "shared", shared)
        try:
            b.switch_to.window(self.main)
            if download_dir:
                b.execute_cdp_cmd("Page.setDownloadBehavior", {"behavior": "allow", "downloadPath": download_dir})
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self._b, name)

    def maximize_window(self):
        pass  # create_chrome-laye maximize aagiduchu

    def quit(self):
        b = self._b
        try:
            handles = b.window_handles
            keep = self.main if self.main in handles else (handles[0] if handles else None)
            for h in handles:  # booking open panna extra tabs; KADAISI window-ai eppavum vidum (Chrome close aagaadhu)
                if h != keep:
                    b.switch_to.window(h)
                    b.close()
            b.switch_to.window(keep)
            self.shared.main_handle = keep
            b.get("about:blank")
            b.execute_cdp_cmd("Network.clearBrowserCookies", {})
            for origin in ("https://www.goindigo.in", "https://goindigo.in"):
                b.execute_cdp_cmd("Storage.clearDataForOrigin", {"origin": origin, "storageTypes": "all"})
        except Exception:
            pass


def _unwrap(value):
    if isinstance(value, ElementProxy):
        return value._el
    if isinstance(value, (list, tuple)):
        return type(value)(_unwrap(v) for v in value)
    if isinstance(value, dict):
        return {k: _unwrap(v) for k, v in value.items()}
    return value


class _Wrapper:
    """TabDriver / ElementProxy common: ella call-um lock + correct tab-la."""

    def _tab(self):
        raise NotImplementedError

    def _wrap(self, value):
        tab = self._tab()
        if isinstance(value, WebElement):
            return ElementProxy(value, tab)
        if isinstance(value, list):
            return [self._wrap(v) for v in value]
        if isinstance(value, dict):
            return {k: self._wrap(v) for k, v in value.items()}
        return value

    def _run(self, fn, *args, **kwargs):
        tab = self._tab()
        with tab.shared.lock:
            tab._activate()
            return self._wrap(fn(*_unwrap(args), **_unwrap(kwargs)))


class ElementProxy(_Wrapper):
    def __init__(self, element: WebElement, tab: "TabDriver"):
        object.__setattr__(self, "_el", element)
        object.__setattr__(self, "_owner", tab)

    def _tab(self):
        return self._owner

    def __getattr__(self, name):
        tab = self._owner
        with tab.shared.lock:          # property (eg: .text) inga run aagum
            tab._activate()
            attr = getattr(self._el, name)
        if callable(attr):
            return lambda *a, **k: self._run(attr, *a, **k)
        return self._wrap(attr)

    def __eq__(self, other):
        return self._el == _unwrap(other)

    def __hash__(self):
        return hash(self._el)


class _SwitchTo:
    def __init__(self, tab: "TabDriver"):
        self.tab = tab

    def window(self, handle):
        with self.tab.shared.lock:
            self.tab.handle = handle
            self.tab._activate(force=True)

    def frame(self, frame):
        with self.tab.shared.lock:
            self.tab._activate()
            self.tab.shared.browser.switch_to.frame(_unwrap(frame))

    def default_content(self):
        with self.tab.shared.lock:
            self.tab._activate(force=True)


class TabDriver(_Wrapper):
    """Oru booking-oda tab (illa isolated window). Normal WebDriver maadhiri use pannalaam."""

    def __init__(self, shared: BatchShared, url: str = "about:blank", download_dir: str | None = None):
        self.shared = shared
        self.context = None
        self.batch_mode = True
        self.print_lock = shared.print_lock
        self.shared_download_dir = shared.download_dir
        b = shared.browser
        with shared.lock:
            params = {"url": url}
            if not SHARE_SESSION:
                self.context = shared.cdp.send("Target.createBrowserContext")["browserContextId"]
                params["browserContextId"] = self.context
                self.handle = shared.cdp.send("Target.createTarget", params)["targetId"]
            else:
                self.handle = b.execute_cdp_cmd("Target.createTarget", params)["targetId"]
            for _ in range(20):  # chromedriver pudhu window-ah paakkura varaikkum
                if self.handle in b.window_handles:
                    break
                time.sleep(0.2)
            self.owned = {self.handle}   # indha booking open panna tabs (popup / boarding pass tab)
            self._activate(force=True)
            try:
                from app import chrome_hidden, hide_window
                hidden = chrome_hidden()
            except Exception:
                hidden = False
            try:
                if hidden:  # Background Mode: pudhu window-um screen-kku veliya
                    hide_window(b)
                else:
                    b.maximize_window()
            except Exception:
                pass
            try:  # ad popup blocker + indha tab download folder
                import app
                b.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": app.AD_POPUP_BLOCKER_JS})
                if download_dir:
                    b.execute_cdp_cmd("Page.setDownloadBehavior",
                                      {"behavior": "allow", "downloadPath": download_dir})
            except Exception:
                pass

    def _tab(self):
        return self

    def _activate(self, force: bool = False):
        """Lock vechirukkumbodhu mattum call pannanum."""
        if force or self.shared.active != self.handle:
            if self.handle is not None:
                self.shared.browser.switch_to.window(self.handle)
            self.shared.active = self.handle

    def _my_targets(self) -> list:
        """Indha booking-oda pages: adhoda context (isolated) / adhu open panna tabs (opener chain)."""
        infos = self.shared.browser.execute_cdp_cmd("Target.getTargets", {}).get("targetInfos", [])
        pages = [t for t in infos if t.get("type") == "page"]
        if self.context:
            return [t["targetId"] for t in pages if t.get("browserContextId") == self.context]
        changed = True
        while changed:  # SHARE_SESSION: opener chain moolama
            changed = False
            for t in pages:
                if t["targetId"] not in self.owned and t.get("openerId") in self.owned:
                    self.owned.add(t["targetId"])
                    changed = True
        alive = {t["targetId"] for t in pages}
        self.owned &= alive
        return [t["targetId"] for t in pages if t["targetId"] in self.owned]

    # ---- WebDriver properties (tab-wise) ----
    @property
    def current_window_handle(self):
        return self.handle

    @property
    def window_handles(self):
        with self.shared.lock:
            mine = set(self._my_targets())
            return [h for h in self.shared.browser.window_handles if h in mine]

    @property
    def switch_to(self):
        return _SwitchTo(self)

    def close(self):
        """Ippo irukkura tab-ah mattum close (browser illa)."""
        with self.shared.lock:
            self._activate()
            self.shared.browser.close()
            self.owned.discard(self.handle)
            self.handle = None
            self.shared.active = None

    def quit(self):
        """Indha booking-oda tabs / context mattum close. Chrome-ah close pannaadhu."""
        b = self.shared.browser
        with self.shared.lock:
            try:
                if self.context:
                    self.shared.cdp.send("Target.disposeBrowserContext", {"browserContextId": self.context})
                else:
                    for tid in self._my_targets():
                        b.execute_cdp_cmd("Target.closeTarget", {"targetId": tid})
            except Exception:
                pass
            self.shared.active = None
            self.handle = None

    def maximize_window(self):
        pass  # browser create pannumbodhe maximize aagiduchu

    def __getattr__(self, name):
        # current_url, title, page_source maadhiri properties + get / find_element /
        # execute_script / execute_cdp_cmd / print_page / back / refresh ... ellam
        b = self.shared.browser
        with self.shared.lock:
            self._activate()
            attr = getattr(b, name)
        if callable(attr):
            return lambda *a, **k: self._run(attr, *a, **k)
        return self._wrap(attr)
