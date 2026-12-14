"""
Loads d:\\Projects\\BP_Portal\\backend\\.env into the environment (every TeSePr app calls load() at start).

.env format:   KEY=value      (# = comment, blank lines ignored, "quotes" optional)
Values in .env win over the built-in defaults. Restart run_all.bat after changing .env.
"""
import os

ROOT = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(ROOT, ".env")
_loaded = False


def load(path: str = ENV_FILE) -> dict:
    """Read .env and put every KEY=value into os.environ. Returns what was loaded."""
    global _loaded
    found = {}
    try:
        with open(path, encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return found
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:                       # KEY=value   # comment
            value = value.split(" #", 1)[0].rstrip()
        if key:
            os.environ[key] = value
            found[key] = value
    _loaded = True
    return found


load()
