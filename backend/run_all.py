"""
Ore command-la ellaa app-um start aagum:

    python D:\\Projects\\BP_Portal\\backend\\run_all.py     (illa  run_all.bat double-click)

  Boarding Pass   -> http://127.0.0.1:5000
  WhatsApp Sender -> http://127.0.0.1:5050
  Flown           -> http://127.0.0.1:5100
  Portal (Login + Settings + moonu tabs) -> http://127.0.0.1:8000   <- idhai open pannunga

Indha oru command-e:
  1. .venv illana create panni packages install pannum (mudhal dhadava mattum; requirements.txt
     maarunaa thirumba install aagum),
  2. port-la pazhaya copy (BP / BP_Portal-oda run_all / web.py / app.py) odikittu irundhaa adhai stop pannum,
  3. moonu app + portal start panni browser-la portal open pannum.
Stop: indha window-la Ctrl+C (illa window-ai close pannunga) -> ellaa app-um stop aagum.

Terminal: colour-oda clean-aa varum. Flask banner / "GET ... 200" maadhiri noise lines maraiyum;
ellaa line-um paakkanumnaa:  $env:BP_VERBOSE = "1"   (colour vendaamnaa:  $env:NO_COLOR = "1")
"""
import envfile  # noqa: F401  (.env settings - first)
import datetime as dt
import os
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser

ROOT = os.path.dirname(os.path.abspath(__file__))
BP_DIR = ROOT   # Boarding Pass app (web.py) indha folder-laye irukku
PROJECT = os.path.dirname(ROOT)   # BP_Portal = frontend\ + backend\ + .venv
VENV_DIR = os.path.join(PROJECT, ".venv")
VENV_PY = os.path.join(VENV_DIR, "Scripts", "python.exe")
REQS = os.path.join(ROOT, "requirements.txt")
INSTALLED_OK = os.path.join(VENV_DIR, "installed.ok")

PORTAL_PORT = int(os.environ.get("PORTAL_PORT", "8000"))
API_PORT = int(os.environ.get("API_PORT", "8800"))   # backend address + frontend folder (api_server.py)
VERBOSE = os.environ.get("BP_VERBOSE") == "1"
READY_TIMEOUT = 90   # seconds (WhatsApp Cloudflare tunnel-ku ~20 sec aagum)

APPS = [
    # (log prefix, display name, folder, script, port, extra env)
    ("BP", "Boarding Pass", BP_DIR, "web.py", 5000, {}),
    ("WhatsApp", "WhatsApp Sender", os.path.join(ROOT, "WhatsApp"), "app.py", 5050, {
        "APP_PORT": "5050",
        # BP download aana "Success Download BP" Excel-ai WhatsApp tool neraa edukkum
        "SUCCESS_BP_FOLDER": os.environ.get("SUCCESS_BP_FOLDER") or os.path.join(BP_DIR, "Success Download BP"),
    }),
    ("Flown", "Flown", os.path.join(ROOT, "Flown"), "web.py", 5100, {"FLOWN_PORT": "5100"}),
]

# Indha scripts odura python process mattum "namma pazhaya copy"-nu stop pannuvom
OUR_SCRIPTS = {"run_all.py", "web.py", "app.py", "portal.py"}


# ---------------------------------------------------------------- console ----

def _enable_ansi() -> bool:
    if os.name != "nt":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetConsoleTitleW("TeSePr")
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        k.SetConsoleMode(h, mode.value | 0x0004)   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        return True
    except Exception:  # noqa: BLE001
        return False


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass
COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR") and _enable_ansi()

BOLD, DIM, RED, GREEN, YELLOW, BLUE, MAGENTA, CYAN, WHITE = "1", "2", "91", "92", "93", "94", "95", "96", "97"
APP_COLOR = {"BP": BLUE, "WhatsApp": GREEN, "Flown": MAGENTA, "Portal": CYAN}
OK, FAIL, DOT = "✓", "✗", "●"
_PRINT = threading.Lock()


def c(text: str, *codes: str) -> str:
    return f"\033[{';'.join(codes)}m{text}\033[0m" if COLOR and codes else text


def say(msg: str = "") -> None:
    with _PRINT:
        print(msg, flush=True)


def box(rows, colour=CYAN, width=58) -> None:
    """rows = list of lines; each line = list of (text, *codes) pieces. Padding plain text-la irundhu."""
    width = max(width, max(len("".join(p[0] for p in row)) for row in rows) + 4)
    out = ["  " + c("┌" + "─" * width + "┐", colour)]
    for row in rows:
        plain = "".join(p[0] for p in row)
        body = "".join(c(p[0], *p[1:]) for p in row)
        out.append("  " + c("│", colour) + "  " + body + " " * max(0, width - 2 - len(plain)) + c("│", colour))
    out.append("  " + c("└" + "─" * width + "┘", colour))
    say("\n".join(out))


def banner() -> None:
    say()
    box([
        [("BP PORTAL", BOLD, WHITE)],
        [("Boarding Pass", BLUE), ("  ·  ", DIM), ("WhatsApp Sender", GREEN), ("  ·  ", DIM), ("Flown", MAGENTA)],
    ])
    say()


def step(n: int, title: str, result: str = "", ok: bool = True) -> None:
    head = c(f"  [{n}/3]", DIM) + " " + title.ljust(18, " ")
    if result:
        head += c(f"{OK} " if ok else f"{FAIL} ", GREEN if ok else RED) + result
    say(head)


def detail(text: str, *codes: str) -> None:
    say("        " + c(text, *(codes or (DIM,))))


# ------------------------------------------------------------- .venv setup ----

def _in_venv() -> bool:
    return os.path.normcase(os.path.abspath(sys.prefix)) == os.path.normcase(VENV_DIR)


def ensure_venv() -> None:
    """.venv python-la odalainaa: .venv ready pannittu adhula indha script-ai thirumba run pannum."""
    if _in_venv():
        if not os.environ.get("BP_SETUP_SHOWN"):
            banner()
            step(1, "Packages", "ready")
        return
    banner()
    if not os.path.isfile(VENV_PY):
        step(1, "Packages", "")
        detail("Creating .venv (first time only)...")
        subprocess.check_call([sys.executable, "-m", "venv", VENV_DIR])
    stale = (not os.path.isfile(INSTALLED_OK)
             or os.path.getmtime(REQS) > os.path.getmtime(INSTALLED_OK))
    if stale:
        detail("Installing packages (takes a few minutes the first time)...")
        pip = [VENV_PY, "-m", "pip", "install", "-q", "--disable-pip-version-check"]
        subprocess.check_call(pip + ["--upgrade", "pip"])
        subprocess.check_call(pip + ["-r", REQS])
        with open(INSTALLED_OK, "w", encoding="utf-8") as f:
            f.write("ok")
        step(1, "Packages", "installed")
    else:
        step(1, "Packages", "ready")
    env = dict(os.environ, BP_SETUP_SHOWN="1")
    child = subprocess.Popen([VENV_PY, os.path.abspath(__file__), *sys.argv[1:]], cwd=ROOT, env=env)
    while True:
        try:
            sys.exit(child.wait())
        except KeyboardInterrupt:
            pass   # Ctrl+C child-kkum pogum; adhu ellaa app-aiyum stop panni mudiyura varaikkum wait


# ------------------------------------------------------- ports / old copies ----

def port_busy(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


XAMPP = os.environ.get("XAMPP_DIR", os.path.join("C:" + os.sep, "xampp"))
MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))


def ensure_mysql() -> None:
    """Records ellaam XAMPP MySQL-la (database 'aeropass'). MySQL odalainaa XAMPP-la irundhu start pannum."""
    if port_busy(MYSQL_PORT):
        detail(f"Database: XAMPP MySQL running (port {MYSQL_PORT}) · data in 'aeropass'")
        return
    mysqld = os.path.join(XAMPP, "mysql", "bin", "mysqld.exe")
    ini = os.path.join(XAMPP, "mysql", "bin", "my.ini")
    if not os.path.isfile(mysqld):
        detail(f"Database: XAMPP MySQL not found in {XAMPP} - install XAMPP or start MySQL yourself", RED)
        return
    detail("Database: starting XAMPP MySQL...")
    flags = (0x00000008 | 0x00000200) if os.name == "nt" else 0   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([mysqld, f"--defaults-file={ini}", "--standalone"], cwd=os.path.join(XAMPP, "mysql"),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    for _ in range(40):
        if port_busy(MYSQL_PORT):
            detail(f"Database: XAMPP MySQL started (port {MYSQL_PORT}) · data in 'aeropass'")
            return
        time.sleep(0.5)
    detail("Database: XAMPP MySQL did not start - open the XAMPP Control Panel and click Start for MySQL", RED)


def _port_pids(ports) -> dict:
    import psutil
    pids = {}
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port in ports and conn.pid:
                pids.setdefault(conn.pid, conn.laddr.port)
    except (psutil.AccessDenied, OSError):
        pass
    return pids


def _is_our_app(proc) -> bool:
    try:
        if "python" not in proc.name().lower():
            return False
        args = [os.path.basename(a).lower() for a in proc.cmdline()[1:]]
        return any(a in OUR_SCRIPTS for a in args)
    except Exception:  # noqa: BLE001
        return False


def _top_launcher(proc):
    """Adhu run_all.py-la irundhu start aanadhunaa, andha run_all-ai return pannum (full tree stop aaga)."""
    try:
        for parent in proc.parents():
            if _is_our_app(parent) and "run_all.py" in [os.path.basename(a).lower() for a in parent.cmdline()]:
                return parent
    except Exception:  # noqa: BLE001
        pass
    return proc


def free_ports() -> None:
    """Port-la namma pazhaya copy irundhaa stop; vera program irundhaa solli exit."""
    ports = [a[4] for a in APPS] + [PORTAL_PORT, API_PORT]
    if not any(port_busy(p) for p in ports):
        step(2, "Ports", f"free  ({', '.join(map(str, ports))})")
        return
    import psutil
    holders = _port_pids(set(ports))
    others = []
    to_stop = {}
    for pid, port in holders.items():
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            continue
        if _is_our_app(proc):
            top = _top_launcher(proc)
            to_stop[top.pid] = top
        else:
            try:
                others.append(f"port {port}: {proc.name()} (PID {pid})")
            except psutil.Error:
                others.append(f"port {port}: PID {pid}")
    if others:
        step(2, "Ports", "in use by other programs", ok=False)
        for o in others:
            detail(o, RED)
        detail("Close them and run again.", YELLOW)
        sys.exit(1)
    stopped = []
    for pid, proc in to_stop.items():
        try:
            script = os.path.basename(proc.cmdline()[-1])
            stopped.append(f"{script}  PID {pid}  ·  {proc.cwd()}")
        except psutil.Error:
            stopped.append(f"PID {pid}")
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 15
    while time.time() < deadline and any(port_busy(p) for p in ports):
        time.sleep(0.5)
    busy = [str(p) for p in ports if port_busy(p)]
    if busy:
        step(2, "Ports", f"still in use: {', '.join(busy)}", ok=False)
        detail("Close the old app window (or restart the PC) and run again.", YELLOW)
        sys.exit(1)
    step(2, "Ports", "freed - old copy stopped")
    for s in stopped:
        detail(s)


# ------------------------------------------------------------- app output ----

_NOISE = re.compile(r"^\s*(\* (Serving Flask app|Debug mode|Running on|Restarting with|Debugger is active|"
                    r"Debugger PIN|Detected change)|WARNING: This is a development server|Press CTRL\+C to quit"
                    r"|=+\s*$"
                    # startup URLs - summary box-laye irukku
                    r"|Open(?: in browser)?\s*:|(?:Web Checkin|Boarding Pass Download):\s+http)")
_ACCESS = re.compile(r'"(?:GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS) [^"]*" (\d{3})')
_ERROR = re.compile(r"Traceback|\bError\b|Exception|\bFAILED\b|\bfailed\b|not found|not reachable|timed out", re.I)
_WARN = re.compile(r"\bWARN(ING)?\b|not available|retry|Action needed", re.I)
_HIGHLIGHT = re.compile(r"Public URL|trycloudflare\.com|Saved|Success", re.I)


def _style(line: str, state: dict) -> str | None:
    """Oru log line -> colour pottu return; noise-naa None (maraiyum)."""
    text = line.rstrip()
    if not text.strip():
        return None
    if state.get("tb"):                                   # Traceback continue aagudhu
        if not text[:1].isspace():
            state["tb"] = False                           # last line = exception message
        return c(text, RED)
    if text.startswith("Traceback"):
        state["tb"] = True
        return c(text, RED, BOLD)
    m = _ACCESS.search(text)
    if m:
        code = int(m.group(1))
        if code < 400 and not VERBOSE:
            return None
        return c(text, DIM) if code < 400 else c(text, RED if code >= 500 else YELLOW)
    if _NOISE.search(text) and not VERBOSE:
        return None
    if _ERROR.search(text):
        return c(text, RED)
    if _WARN.search(text):
        return c(text, YELLOW)
    if _HIGHLIGHT.search(text):
        return c(text, CYAN)
    return text


def log_line(name: str, text: str) -> None:
    stamp = c(dt.datetime.now().strftime("%H:%M:%S"), DIM)
    tag = c(f"{name:<9}", APP_COLOR.get(name, WHITE), BOLD)
    say(f"  {stamp}  {tag}{c('│', DIM)} {text}")


def pipe_output(name: str, stream) -> None:
    state = {}
    recent = {}   # same line 15 sec-kulla thirumba vandhaa (WhatsApp debug reloader) maraiyum
    for line in iter(stream.readline, ""):
        styled = _style(line, state)
        if styled is None:
            continue
        now = time.time()
        if not state.get("tb") and now - recent.get(line.strip(), 0) < 15:
            continue
        recent[line.strip()] = now
        log_line(name, styled)


# ---------------------------------------------------------------- run apps ----

_STOPPING = threading.Event()


def stop_all(procs) -> None:
    for _, p in procs:
        if p.poll() is None:
            # /T: child process-um (WhatsApp reloader, cloudflared) serthu stop aagum
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def watch_crashes(procs) -> None:
    """Oru app nindhuduchunaa red-la sollum, apram thaane thirumba start pannum
    (10 s, adhuvum nindhaa 20 s, 40 s ... max 2 min; 10 min ozhunga odinaa thirumba 10 s-la irundhu)."""
    wait = {}     # name -> next wait (seconds)
    due = {}      # name -> restart time
    started = {name: time.time() for name, _ in procs}
    while not _STOPPING.is_set():
        for i, (name, p) in enumerate(list(procs)):
            if _STOPPING.is_set():
                break
            if p.poll() is None:
                if time.time() - started.get(name, 0) > 600:
                    wait.pop(name, None)
                continue
            if name not in due:
                w = wait.get(name, 10)
                due[name] = time.time() + w
                wait[name] = min(w * 2, 120)
                log_line(name, c(f"{FAIL} stopped (exit code {p.returncode}) - starting it again in {w}s", RED, BOLD))
            elif time.time() >= due[name]:
                due.pop(name)
                app = next(a for a in APPS if a[0] == name)
                try:
                    procs[i] = (name, _spawn(app))
                    started[name] = time.time()
                    log_line(name, c(f"{OK} started again", GREEN, BOLD))
                except Exception as e:  # noqa: BLE001
                    log_line(name, c(f"{FAIL} could not start again ({e})", RED, BOLD))
        time.sleep(2)


def _spawn(app):
    name, _, folder, script, _, extra = app
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", **extra)
    env.pop("BP_SETUP_SHOWN", None)
    p = subprocess.Popen([sys.executable, script], cwd=folder, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace")
    threading.Thread(target=pipe_output, args=(name, p.stdout), daemon=True).start()
    return p


def start_apps():
    step(3, "Starting apps")
    procs = []
    for app in APPS:
        procs.append((app[0], _spawn(app)))

    started = time.time()
    ready = {}
    pending = {a[0] for a in APPS}
    while pending and time.time() - started < READY_TIMEOUT:
        for name, label, _, _, port, _ in APPS:
            if name in pending and port_busy(port):
                pending.discard(name)
                ready[name] = time.time() - started
                say("        " + c(DOT, APP_COLOR[name]) + f" {label:<16}" + c(f":{port}  ", DIM)
                    + c(f"{OK} ready", GREEN) + c(f"  {ready[name]:.1f}s", DIM))
        for name, p in procs:
            if name in pending and p.poll() is not None:
                pending.discard(name)
                say("        " + c(f"{FAIL} {name} stopped (exit code {p.returncode})", RED, BOLD))
        time.sleep(0.5)
    for name in pending:
        say("        " + c(f"{FAIL} {name} not ready after {READY_TIMEOUT}s - see its log lines", YELLOW))
    return procs, ready


def start_portal():
    """Portal indha process-laye; Flask banner / request logs illaama."""
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    from werkzeug.serving import make_server
    sys.path.insert(0, ROOT)
    os.chdir(ROOT)
    import portal
    return make_server("0.0.0.0", PORTAL_PORT, portal.app, threaded=True)


def summary(ready: dict) -> None:
    all_ok = len(ready) == len(APPS)
    rows = [[(f"{OK} All apps are running" if all_ok else "! Some apps did not start", BOLD,
              GREEN if all_ok else YELLOW)], [("",)]]
    rows.append([("TeSePr (open this)", BOLD, WHITE), (f" http://127.0.0.1:{API_PORT}", BOLD, CYAN)])
    rows.append([("Settings backend    ", DIM), (f"http://127.0.0.1:{PORTAL_PORT}", DIM)])
    for name, label, _, _, port, _ in APPS:
        mark = (f"  {OK}", GREEN) if name in ready else (f"  {FAIL}", RED)
        rows.append([(f"{label:<20}", APP_COLOR[name]), (f"http://127.0.0.1:{port}", DIM), mark])
    try:   # WhatsApp PDF-kku Cloudflare public link (tunnel.py ezhudhum)
        with open(os.path.join(ROOT, "WhatsApp", ".tunnel_url"), encoding="utf-8") as f:
            tunnel_url = f.read().strip()
    except OSError:
        tunnel_url = ""
    if tunnel_url:
        rows += [[("",)], [("WhatsApp PDF link   ", DIM), (tunnel_url, CYAN)]]
    rows += [[("",)],
             [("Login   ", DIM), ("Admin / Password@123", WHITE), ("  (change it in Settings)", DIM)],
             [("Stop    ", DIM), ("Ctrl+C", WHITE), (" in this window", DIM)]]
    say()
    box(rows, GREEN if all_ok else YELLOW)
    say()
    say("  " + c("Live logs", BOLD) + c("  (errors in red · set BP_VERBOSE=1 to see every line)", DIM))
    say("  " + c("─" * 60, DIM))


def main() -> None:
    ensure_venv()
    free_ports()
    ensure_mysql()
    procs, ready = start_apps()
    try:
        server = start_portal()
        # Backend address (the frontend talks only to this) + the frontend folder for this PC
        import api_server
        threading.Thread(target=api_server.make().serve_forever, daemon=True, name="api-server").start()
        import public_access
        import cloud_link

        def _on_url(name, url):
            if name != "portal":
                return
            say("\n  " + c("Internet address (Settings > Internet Access): ", BOLD) + c(url, BOLD, CYAN) + "\n")
            cloud_link.publish_soon(url, say=lambda m: say("  " + c(m, DIM)))   # Pages frontend -> this address

        # ONE tunnel for the whole backend (api_server). WhatsApp keeps its own for the PDF links.
        if public_access.start_tunnels({"portal": API_PORT}, on_url=_on_url):
            detail("Internet Access starting (address shows in a few seconds)", DIM)
        summary(ready)
        threading.Thread(target=watch_crashes, args=(procs,), daemon=True).start()
        try:   # Update\ folder = only the frontend files changed since the last upload (tools\frontend_update.py)
            sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
            import frontend_update
            frontend_update.watch(say=lambda m: say("  " + c(m, BOLD, YELLOW)))
        except Exception as e:  # noqa: BLE001
            detail(f"Update folder watcher not started ({e})", DIM)
        if os.environ.get("BP_NO_BROWSER") != "1":
            threading.Timer(1.0, webbrowser.open, args=(f"http://127.0.0.1:{API_PORT}",)).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _STOPPING.set()
        say()
        say("  " + c("Stopping all apps...", YELLOW))
        try:
            import public_access
            public_access.stop_tunnels()
        except Exception:
            pass
        stop_all(procs)
        say("  " + c(f"{OK} Stopped. Bye!", GREEN))


if __name__ == "__main__":
    main()
