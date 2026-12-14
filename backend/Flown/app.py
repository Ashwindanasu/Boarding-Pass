"""
IndiGo Flight Status Checker (Flown / Un-Flown)
-------------------------------------------------
Terminal se PNR and Last Name input vaangi, IndiGo "My Bookings" page ah
automatic ha open panni, human-typing mathiri delay vaichu values ah fill
panni, "Get Started" button ah click panni, next page kuponga.

Requirements:
    pip install selenium

Also venum: Chrome browser + matching chromedriver
(Selenium Manager automatic ha chromedriver download pannidum if you're
using Selenium >= 4.6, so neenga separate ha install pannanum theva illa.)

Run:
    python app.py
"""

import os
import random
import re
import time

from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

BOOKING_URL = "https://www.goindigo.in/account/my-bookings.html"

# ---- Selectors: IndiGo site structure maaruna, ithanaiyum maarum. ----
PNR_INPUT_SELECTOR = (By.CSS_SELECTOR, "input[placeholder*='PNR' i]")
LAST_NAME_INPUT_SELECTOR = (By.CSS_SELECTOR, "input[placeholder*='Last Name' i]")
GET_STARTED_BUTTON_SELECTOR = (By.XPATH, "//button[contains(., 'Get Started') or contains(., 'GET STARTED')]")
COOKIE_ACCEPT_SELECTOR = (By.XPATH, "//a[contains(., 'Accept All')] | //button[contains(., 'Accept All') or contains(., 'Accept Essential Only')]")
ERROR_TOAST_XPATH = "//*[contains(text(), 'Something went wrong') or contains(text(), 'session expired')]"
MAX_ATTEMPTS = 3


def accept_cookies(driver) -> None:
    """Cookie banner irundha 'Accept' click pannum."""
    try:
        btn = WebDriverWait(driver, 5).until(EC.element_to_be_clickable(COOKIE_ACCEPT_SELECTOR))
        driver.execute_script("arguments[0].click();", btn)
        human_pause(0.5, 1.0)
    except Exception:
        pass  # Banner illa — paravala


def error_shown(driver) -> bool:
    return any(e.is_displayed() for e in driver.find_elements(By.XPATH, ERROR_TOAST_XPATH))


def is_booking_success(driver) -> bool:
    """Itinerary / booking details render aagirukka nu check pannum."""
    if driver.current_url != BOOKING_URL:
        return True
    try:
        text = driver.find_element(By.TAG_NAME, "body").text
        return any(k in text for k in ["Your Itinerary", "Your itinerary", "Confirmed", "Modify", "Pax", "FLOWN", "UN-FLOWN"])
    except Exception:
        return False


def close_error_toast(driver) -> None:
    """Error toast oda X button ah click pannum (irundha)."""
    for toast in driver.find_elements(By.XPATH, ERROR_TOAST_XPATH):
        try:
            close_btn = toast.find_element(
                By.XPATH,
                "./ancestor::*[contains(@class, 'toast') or self::div or self::ul or self::li][1]//*[self::button or self::span or self::a][contains(@class, 'close') or text()='×' or text()='X']"
            )
            driver.execute_script("arguments[0].click();", close_btn)
        except Exception:
            try:
                close_btn = toast.find_element(By.XPATH, "./ancestor::*[.//button][1]//button")
                driver.execute_script("arguments[0].click();", close_btn)
            except Exception:
                pass


def human_type(element, text: str, min_delay: float = 0.4, max_delay: float = 1.2) -> None:
    """Ovvoru character kum vera vera (different) delay vechu type pannum."""
    for ch in text:
        element.send_keys(ch)
        r = random.random()
        if r < 0.15:
            delay = random.uniform(1.5, 3.0)            # sila neram long pause
        elif r < 0.45:
            delay = random.uniform(0.15, min_delay)     # fast
        else:
            delay = random.uniform(min_delay, max_delay)  # normal
        print(f"  typed '{ch}' -> wait {delay:.2f}s")
        time.sleep(delay)
    time.sleep(random.uniform(0.3, 0.8))


def safe_click(driver, element) -> None:
    """Normal click; if another element (popup/overlay) covers it, click via JavaScript."""
    try:
        element.click()
    except Exception:
        driver.execute_script("arguments[0].scrollIntoView({block: 'center'}); arguments[0].click();", element)


def human_pause(min_delay: float = 0.5, max_delay: float = 1.6) -> None:
    time.sleep(random.uniform(min_delay, max_delay))


def chrome_hidden() -> bool:
    """Settings -> 5. Background Mode ON-aa? (portal settings, database-la)"""
    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import automation
        return str(automation.settings().get("chrome.hidden", "0")) == "1"
    except Exception:
        return False


def create_driver():
    options = webdriver.ChromeOptions()
    if chrome_hidden():  # screen-kku veliya - theriyaadhu, aanaa normal Chrome-aa odum
        options.add_argument("--window-position=-32000,-32000")
        options.add_argument("--window-size=1400,950")
        options.add_argument("--disable-backgrounding-occluded-windows")
        options.add_argument("--disable-renderer-backgrounding")
        options.add_argument("--disable-background-timer-throttling")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    return webdriver.Chrome(options=options)


TITLE_NAME_RE = re.compile(r"^(MR|MRS|MS|MISS|MSTR|MASTER|DR|INF|CHD)\.?\s+([A-Z][A-Z .'-]{1,60})$", re.I)
FLOWN_RE = re.compile(r"\b(UN[-\s]?FLOWN|NOT\s+FLOWN|FLOWN)\b", re.I)
NAME_LIKE_RE = re.compile(r"^[A-Za-z][A-Za-z.' -]{2,45}$")
DEBUG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "debug_pages")


def _flown_word(text):
    m = FLOWN_RE.search(text or "")
    if not m:
        return None
    w = m.group(1).upper()
    return "UN-FLOWN" if w.startswith(("UN", "NOT")) else "FLOWN"


def combine_status(statuses):
    """FLOWN + FLOWN -> FLOWN, UN-FLOWN + UN-FLOWN -> UN-FLOWN, mixed -> PARTIAL."""
    s = {x for x in statuses if x}
    if not s:
        return None
    if len(s) == 1:
        return s.pop()
    return "PARTIAL"


def extract_passengers(lines, last_name=""):
    """
    Find passenger names on the itinerary page and the Flown / Un-Flown status near each name.
    Returns [{"name": ..., "status": ...}]  (status may be None if not shown next to the name)
    """
    last_up = last_name.strip().upper()
    found = []   # (line_index, NAME)
    for i, raw in enumerate(lines):
        line = FLOWN_RE.sub("", raw).strip(" -|:")
        m = TITLE_NAME_RE.match(line)
        if m:
            found.append((i, f"{m.group(1).upper().rstrip('.')} {m.group(2).strip().upper()}"))
        elif last_up and NAME_LIKE_RE.match(line) and last_up in line.upper().split() \
                and 2 <= len(line.split()) <= 5 and not line.lower().startswith("hello"):
            found.append((i, line.upper()))

    by_name = {}
    order = []
    for k, (i, name) in enumerate(found):
        nxt = found[k + 1][0] if k + 1 < len(found) else len(lines)
        status = _flown_word(lines[i])
        for j in range(i + 1, min(nxt, i + 12)):        # status shown after the name
            status = status or _flown_word(lines[j])
        if not status:                                   # status shown just before the name
            for j in range(max(0, i - 3), i):
                status = status or _flown_word(lines[j])
        key = re.sub(r"^(MR|MRS|MS|MISS|MSTR|MASTER|DR|INF|CHD) ", "", name)
        if key not in by_name:
            by_name[key] = {"name": name, "statuses": []}
            order.append(key)
        by_name[key]["statuses"].append(status)

    return [{"name": by_name[k]["name"], "status": combine_status(by_name[k]["statuses"])} for k in order]


def extract_result(driver, last_name="") -> dict:
    """Read booking details + each passenger's Flown / Un-Flown status from the itinerary page."""
    page_text = driver.find_element(By.TAG_NAME, "body").text
    lines = [l.strip() for l in page_text.splitlines() if l.strip()]

    details, hello_name, pax_count, booking = [], "", None, ""
    for line in lines:
        if len(line) < 80 and any(w in line for w in ["Hello ", "PNR:", "Confirmed", "Your Itinerary", "Pax"]):
            if line not in details:
                details.append(line)
        if line.startswith("Hello ") and not hello_name:
            hello_name = line[6:].strip().upper()
        m = re.fullmatch(r"(\d+)\s*Pax", line, re.I)
        if m and pax_count is None:
            pax_count = int(m.group(1))
        if line.lower() in ("confirmed", "cancelled", "canceled", "on hold") and not booking:
            booking = line.title()

    # Page-wide status (used when a passenger has no status next to their name)
    upper = page_text.upper()
    has_unflown = bool(re.search(r"\bUN[-\s]?FLOWN\b|\bNOT\s+FLOWN\b", upper))
    has_flown = bool(re.search(r"\bFLOWN\b", re.sub(r"\bUN[-\s]?FLOWN\b|\bNOT\s+FLOWN\b", " ", upper)))
    page_status = combine_status(["UN-FLOWN" if has_unflown else None, "FLOWN" if has_flown else None])

    passengers = extract_passengers(lines, last_name)
    if not passengers and hello_name:
        passengers = [{"name": hello_name, "status": None}]
    for p in passengers:
        if not p["status"]:
            p["status"] = page_status if page_status in ("FLOWN", "UN-FLOWN") else (page_status or "UNKNOWN")

    status = combine_status([p["status"] for p in passengers]) or page_status or "CONFIRMED (no Flown/Un-Flown text)"
    note = ""
    if pax_count and len(passengers) < pax_count:
        note = f"Only {len(passengers)} of {pax_count} passenger names found on the page"

    return {"status": status, "passengers": passengers, "pax_count": pax_count or len(passengers),
            "booking": booking or "Confirmed", "details": details, "note": note, "url": driver.current_url}


# ------------------------------------------------------- Sector-wise Flown ----
# IndiGo page-la (print section) ovvoru passenger-kkum ovvoru leg: 'HYD-AMD', 'AMD-HYD', 'HYD-VGA No show'.
# Connecting flight (AMD-MAA = AMD-BLR + BLR-MAA) -> rendu leg-um paakkanum.

def parse_sector(text):
    """'AMD-MAA' / 'amd to maa' / 'AMDMAA' -> ('AMD', 'MAA'); 'AMD' -> ('AMD', '')."""
    t = re.sub(r"\bTO\b", " ", (text or "").upper())
    codes = re.findall(r"[A-Z]{3}", re.sub(r"[^A-Z]", " ", t).replace(" ", " ")) or re.findall(r"[A-Z]{3}", t)
    return (codes[0] if codes else "", codes[1] if len(codes) > 1 else "")


def _name_key(text):
    t = re.sub(r"[^A-Z ]", " ", (text or "").upper()).split()
    return [w for w in t if w not in ("MR", "MRS", "MS", "MISS", "MSTR", "MASTER", "DR", "INF", "CHD")]


def extract_legs(html, visible):
    """[{name, legs: [{sector, status, note}]}] from the itinerary print section.
    Leg with 'No show' chip -> UN-FLOWN; chip with 'Flown' -> FLOWN; no chip -> passenger's visible status."""
    seen = {" ".join(_name_key(p.get("name"))): p.get("status") for p in visible or []}
    out = []
    for block in re.split(r'class="print-passenger__details__name"', html or "")[1:]:
        head = block.split("</p>", 1)[0]
        m = re.search(r"</span>\s*([^<]+?)\s*<span", head)
        name = " ".join(_name_key(m.group(1) if m else re.sub(r"<[^>]+>", " ", head)))
        name = re.sub(r"\b(ADULT|MALE|FEMALE|CHILD|INFANT)\b", "", name).strip()
        base = seen.get(name) or next((st for k, st in seen.items() if k and (k in name or name in k)), None)
        legs = []
        for cell in re.findall(r'<div class="print-passenger-row">\s*<b class="print-passenger-col">(.*?)</b>', block, re.S):
            text = " ".join(re.sub(r"<[^>]+>", " ", cell).split())
            sm = re.match(r"([A-Z]{3})\s*-\s*([A-Z]{3})\s*(.*)", text)
            if not sm:
                continue  # 'Sector' heading
            chip = sm.group(3).strip()
            low = chip.lower()
            if "no show" in low or "no-show" in low or "un" in low and "flown" in low:
                st = "UN-FLOWN"
            elif "flown" in low:
                st = "FLOWN"
            elif base in ("FLOWN", "PARTIAL"):
                st = "FLOWN"
            elif base == "UN-FLOWN":
                st = "UN-FLOWN"
            else:
                st = "NOT FLOWN YET"
            label = chip or {"FLOWN": "Flown", "UN-FLOWN": "Un-Flown"}.get(st, "Not flown yet")
            legs.append({"sector": f"{sm.group(1)}-{sm.group(2)}", "from": sm.group(1), "to": sm.group(2),
                         "status": st, "note": chip, "label": label})
        if name and legs:
            out.append({"name": name, "legs": legs})
    return out


def _leg_chain(legs, frm, to):
    """frm -> to varaikkum continuous legs (connecting). to illana: frm-la start aagura journey."""
    for i, leg in enumerate(legs):
        if leg["from"] != frm:
            continue
        chain = [leg]
        if to and leg["to"] == to:
            return chain
        j = i
        while j + 1 < len(legs) and legs[j + 1]["from"] == legs[j]["to"] and legs[j + 1]["to"] != frm:
            j += 1
            chain.append(legs[j])
            if to and legs[j]["to"] == to:
                return chain
        if not to:
            return chain
    return []


def sector_status(res, last_name, first_name, sector):
    """Indha passenger + sector-kku Flown result: (status, detail, passenger name) / None (sector / legs illa)."""
    frm, to = parse_sector(sector)
    if not frm or not res.get("legs"):
        return None
    last, first = _name_key(last_name), _name_key(first_name)
    pax = None
    for p in res["legs"]:
        words = p["name"].split()
        if last and all(w in words or w in p["name"].replace(" ", "") for w in last) and \
                (not first or all(w in words or w in p["name"].replace(" ", "") for w in first)):
            pax = p
            break
    if pax is None:
        return None
    chain = _leg_chain(pax["legs"], frm, to)
    want = f"{frm}-{to}" if to else frm
    if not chain:
        return ("SECTOR NOT FOUND", f"{want} is not in this booking. Sectors: "
                + ", ".join(l["sector"] for l in pax["legs"]), pax["name"], [])
    statuses = [l["status"] for l in chain]
    if all(s == "FLOWN" for s in statuses):
        status = "FLOWN"
    elif any(s == "UN-FLOWN" for s in statuses):
        status = "UN-FLOWN"
    else:
        status = "NOT FLOWN YET"
    detail = " · ".join(f"{l['sector']}: {l['label']}" for l in chain)
    return status, detail, pax["name"], [{"sector": l["sector"], "label": l["label"], "status": l["status"]} for l in chain]


def legs_summary(res, last_name, first_name):
    """Sector kudukkala-na: indha passenger-oda ELLAA legs (mixed -> PARTIAL). (status, detail, name) / None."""
    last, first = _name_key(last_name), _name_key(first_name)
    for p in res.get("legs") or []:
        words, joined = p["name"].split(), p["name"].replace(" ", "")
        if last and all(w in words or w in joined for w in last) and (not first or all(w in words or w in joined for w in first)):
            st = {l["status"] for l in p["legs"]}
            status = (st.pop() if len(st) == 1 else "PARTIAL" if {"FLOWN", "UN-FLOWN"} <= st else "NOT FLOWN YET")
            if len(p["legs"]) < 2:
                return None
            detail = " · ".join(f"{l['sector']}: {l['label']}" for l in p["legs"])
            return status, detail, p["name"], [{"sector": l["sector"], "label": l["label"], "status": l["status"]}
                                               for l in p["legs"]]
    return None


def save_debug_page(driver, pnr):
    """Save the itinerary page (text + HTML) so the parsing can be checked / improved."""
    try:
        os.makedirs(DEBUG_DIR, exist_ok=True)
        base = os.path.join(DEBUG_DIR, f"{pnr}_{time.strftime('%Y%m%d_%H%M%S')}")
        with open(base + ".txt", "w", encoding="utf-8") as f:
            f.write(driver.find_element(By.TAG_NAME, "body").text)
        with open(base + ".html", "w", encoding="utf-8") as f:
            f.write(driver.page_source)
        return base + ".txt"
    except Exception:
        return ""


def check_booking(driver, pnr: str, last_name: str, manual_wait: int = 0, log=print) -> dict:
    """
    Oru PNR ah check panni result dict return pannum:
        {"status": ..., "details": [...], "url": ..., "error": ...}
    manual_wait > 0 na, auto fail aana browser-la manual ah try panna avlo seconds wait pannum.
    """
    wait = WebDriverWait(driver, 20)
    moved = False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        log(f"[{pnr}] Opening IndiGo 'My Bookings' page" + (f" (try {attempt} of {MAX_ATTEMPTS})" if attempt > 1 else ""))
        driver.get(BOOKING_URL)
        wait.until(lambda d: d.execute_script("return document.readyState") == "complete")
        human_pause(2.5, 4.0)
        accept_cookies(driver)

        pnr_field = wait.until(EC.element_to_be_clickable(PNR_INPUT_SELECTOR))
        log(f"[{pnr}] Typing PNR {pnr} and Last Name {last_name}")
        safe_click(driver, pnr_field)
        pnr_field.send_keys(Keys.CONTROL, "a", Keys.DELETE)
        human_pause(0.2, 0.5)
        human_type(pnr_field, pnr)

        last_name_field = wait.until(EC.element_to_be_clickable(LAST_NAME_INPUT_SELECTOR))
        safe_click(driver, last_name_field)
        last_name_field.send_keys(Keys.CONTROL, "a", Keys.DELETE)
        human_pause(0.2, 0.5)
        human_type(last_name_field, last_name)

        human_pause(0.5, 1.0)
        get_started_btn = wait.until(EC.element_to_be_clickable(GET_STARTED_BUTTON_SELECTOR))
        log(f"[{pnr}] Clicking Get Started — waiting for the booking to open")
        safe_click(driver, get_started_btn)

        for _ in range(8):
            time.sleep(1)
            if is_booking_success(driver):
                moved = True
                break
            if error_shown(driver):
                break
        if moved:
            break

        if error_shown(driver):
            log(f"[{pnr}] Error message appeared. Closing it and clicking again...")
            close_error_toast(driver)
            human_pause(2.0, 3.0)
            try:
                safe_click(driver, get_started_btn)
                for _ in range(6):
                    time.sleep(1)
                    if is_booking_success(driver):
                        moved = True
                        break
            except Exception:
                pass
        if moved:
            break
        human_pause(3.0, 5.0)

    if not moved and manual_wait > 0:
        log(f"[{pnr}] Could not open automatically. Try manually in the Chrome window (waiting {manual_wait}s)...")
        try:
            WebDriverWait(driver, manual_wait).until(lambda d: is_booking_success(d))
            moved = True
        except Exception:
            pass

    if not moved:
        return {"status": "FAILED", "passengers": [], "pax_count": None, "details": [], "url": driver.current_url,
                "error": "Booking page did not open (wrong PNR/Last Name, or blocked by the site)"}

    log(f"[{pnr}] Booking page opened — reading Flown / Un-Flown for every passenger")
    human_pause(2.5, 4.0)   # let the passenger section finish loading
    page_file = save_debug_page(driver, pnr)
    try:
        result = extract_result(driver, last_name)
        try:  # ovvoru passenger-oda ovvoru leg (sector-wise check-kku)
            result["legs"] = extract_legs(driver.page_source, result["passengers"])
        except Exception:
            result["legs"] = []
        result["error"] = ""
        result["page_file"] = page_file
        for p in result["passengers"]:
            log(f"[{pnr}]   {p['name']}: {p['status']}")
        if result.get("note"):
            log(f"[{pnr}]   Note: {result['note']}")
        return result
    except Exception as e:
        return {"status": "ERROR", "passengers": [], "pax_count": None, "details": [], "url": driver.current_url,
                "error": str(e), "page_file": page_file}


def get_booking_status(pnr: str, last_name: str) -> None:
    """Terminal (CLI) mode."""
    driver = create_driver()
    try:
        result = check_booking(driver, pnr, last_name, manual_wait=120)
        print()
        print("=" * 60)
        for p in result["passengers"]:
            print(f"  {p['name']:<35} {p['status']}")
        print()
        print(f"PNR Status: {result['status']}")
        if result.get("error"):
            print(f"Error: {result['error']}")
        print()
        input("Browser ah close panna Enter press pannunga...")
    finally:
        driver.quit()


if __name__ == "__main__":
    pnr_input = input("Enter PNR: ").strip().upper()
    last_name_input = input("Enter Last Name: ").strip()
    get_booking_status(pnr_input, last_name_input)
