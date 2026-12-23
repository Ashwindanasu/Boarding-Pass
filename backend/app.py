"""
IndiGo Boarding Pass Checker
----------------------------
Booking open aana apram "Download Boarding Pass" irundha PDF-ah download pannum.

Terminal se PNR and Last Name input vaangi, IndiGo "My Bookings" page ah
automatic ha open panni, human-typing mathiri delay vaichu values ah fill
panni, "Get Started" button ah click panni, next page kuponga.

Requirements:
    pip install undetected-chromedriver selenium

Run:
    python app.py
"""

import envfile  # noqa: F401  (.env settings - first)
import base64
import contextlib
import io
import json
import os
import re
import shutil
import random
import threading
import time
import urllib.request
import zipfile

import undetected_chromedriver as uc
import urllib3

# undetected_chromedriver: namma quit() pannina apram Python garbage collect pannumbodhu
# __del__ thirumba quit panni "OSError: [WinError 6] The handle is invalid" print pannum
# (Chrome already close aagiduchu, harmless). One-by-one mode-la ovvoru booking-kkum varum -> amaidhi.
_uc_del = uc.Chrome.__del__


def _quiet_uc_del(self):
    try:
        _uc_del(self)
    except Exception:
        pass


uc.Chrome.__del__ = _quiet_uc_del
from pypdf import PdfReader, PdfWriter
from selenium.common.exceptions import StaleElementReferenceException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.print_page_options import PrintOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

BOOKING_URL = "https://www.goindigo.in/account/my-bookings.html"

# ---- Selectors: IndiGo site structure maaruna, ithanaiyum maarum. ----
PNR_INPUT_SELECTOR = (By.CSS_SELECTOR, "input[placeholder*='PNR' i]")
LAST_NAME_INPUT_SELECTOR = (By.CSS_SELECTOR, "input[placeholder*='Last Name' i]")
GET_STARTED_BUTTON_SELECTOR = (By.XPATH, "//button[contains(., 'Get Started') or contains(., 'GET STARTED')]")
COOKIE_ACCEPT_SELECTOR = (By.XPATH, "//a[contains(., 'Accept All')] | //button[contains(., 'Accept All') or contains(., 'Accept Essential Only')]")
ERROR_TOAST_XPATH = "//*[contains(text(), 'Something went wrong') or contains(text(), 'session expired')]"
_LOWER = "translate(normalize-space(text()), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')"
BOARDING_PASS_XPATH = f"//*[contains({_LOWER}, 'boarding pass')]"
MODIFY_XPATH = f"//*[self::button or self::a or self::span or self::div][{_LOWER}='modify']"
# Boarding pass page "Quick Actions"-la irukkura "Download" (exact text) - "Download App" illa
DOWNLOAD_EXACT_XPATH = f"//*[{_LOWER}='download']"
DOWNLOAD_XPATH = f"//*[self::button or self::a or self::span][starts-with({_LOWER}, 'download')]"
# Chrome-oda raw download / print files (temporary, ovvoru PNR-kum oru sub-folder)
DOWNLOAD_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "downloads")


def _default_save_dir() -> str:
    """Final boarding pass PDF save aagura folder: Google Drive 'My Drive/IndiGo Boarding Pass'.

    BP_SAVE_DIR environment variable set panna adhu use aagum. Google Drive for Desktop
    illana project-oda downloads folder.
    """
    if os.environ.get("BP_SAVE_DIR"):
        return os.environ["BP_SAVE_DIR"]
    for my_drive in (os.path.join(os.path.expanduser("~"), "My Drive"),  # Drive mirror mode
                     r"G:\My Drive"):                                        # Drive stream mode
        if os.path.isdir(my_drive):
            return os.path.join(my_drive, "IndiGo Boarding Pass")
    return DOWNLOAD_ROOT


SAVE_DIR = _default_save_dir()
# .env GOOGLE_DRIVE / SERVER (bp_storage.py): GOOGLE_DRIVE=False -> PDFs saved on this PC (not Drive) + server
import bp_storage  # noqa: E402
DRIVE_SAVE_DIR = SAVE_DIR   # Google Drive folder (GOOGLE_DRIVE=True)
SAVE_DIR = bp_storage.bp_save_dir(SAVE_DIR)


def refresh_save_dir() -> str:
    """.env-ah thirumba padichu SAVE_DIR set pannum (restart illaama GOOGLE_DRIVE maathinaalum sari)."""
    global SAVE_DIR
    SAVE_DIR = bp_storage.bp_save_dir(DRIVE_SAVE_DIR)
    return SAVE_DIR
MAX_ATTEMPTS = 3
BOARDING_PASS_CLICK_DELAY = 10  # Boarding Pass button click pannradhukku munnaadi wait (seconds)


def chrome_major_version() -> int | None:
    """PC-la install aagi irukkura Chrome-oda major version (eg: 156) ah kandupidikkum.

    undetected-chromedriver default-ah latest ChromeDriver-ah download pannum. Adhu
    install aana Chrome version-oda match aagalana Chrome open aagaama hang aagidum.
    """
    try:
        import winreg
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, r"Software\Google\Chrome\BLBeacon") as key:
                    version, _ = winreg.QueryValueEx(key, "version")
                    return int(version.split(".")[0])
            except OSError:
                continue
    except ImportError:  # Windows illa (Linux/macOS)
        pass
    return None


# eScan antivirus C:\Users / ProgramData-la irundhu odura chromedriver.exe-ai quarantine / terminate
# pannum. Adhanaala driver-ai C:\BoardingPassDriver-la vekkurom (BP_DRIVER_DIR env-la maatthalaam).
DRIVER_DIR = os.environ.get("BP_DRIVER_DIR", r"C:\BoardingPassDriver")
_DRIVER_LOCK = threading.Lock()


def ensure_chromedriver(major: int | None) -> str | None:
    """Chrome version-kku match aana patched chromedriver DRIVER_DIR-la (illana download + patch).
    Path return pannum; mudiyalana None (appo undetected-chromedriver default folder)."""
    if not major:
        return None
    exe = os.path.join(DRIVER_DIR, f"chromedriver_{major}.exe")  # version-wise tani file (odura file-ai overwrite illa)
    with _DRIVER_LOCK:
        try:
            from undetected_chromedriver.patcher import Patcher
            if not os.path.exists(exe):
                os.makedirs(DRIVER_DIR, exist_ok=True)
                with urllib.request.urlopen("https://googlechromelabs.github.io/chrome-for-testing/"
                                            "latest-versions-per-milestone-with-downloads.json", timeout=30) as r:
                    version = json.load(r)["milestones"][str(major)]["version"]
                url = (f"https://storage.googleapis.com/chrome-for-testing-public/{version}/win64/"
                       "chromedriver-win64.zip")
                print(f"ChromeDriver {version} download pannuren -> {exe}")
                with urllib.request.urlopen(url, timeout=120) as r:
                    data = r.read()
                tmp = exe + ".part"
                with zipfile.ZipFile(io.BytesIO(data)) as z, open(tmp, "wb") as f:
                    f.write(z.read("chromedriver-win64/chromedriver.exe"))
                os.replace(tmp, exe)
            patcher = Patcher(executable_path=exe, version_main=major)
            if not patcher.is_binary_patched():
                patcher.patch_exe()
            return exe
        except Exception as e:
            print(f"  {DRIVER_DIR}-la ChromeDriver ready panna mudiyala ({e}); default folder use pannuren.")
            return None


def accept_cookies(driver) -> None:
    """Cookie banner irundha 'Accept' click pannum."""
    try:
        btn = WebDriverWait(driver, 5).until(EC.element_to_be_clickable(COOKIE_ACCEPT_SELECTOR))
        driver.execute_script("arguments[0].click();", btn)
        human_pause(0.5, 1.0)
    except Exception:
        pass  # Banner illa — paravala


def error_shown(driver) -> bool:
    for e in driver.find_elements(By.XPATH, ERROR_TOAST_XPATH):
        try:
            if e.is_displayed():
                return True
        except StaleElementReferenceException:  # toast maraindhuduchu
            continue
    return False


# Get Started-kku apram IndiGo kaattura "booking kidaikkala / PNR thappu" maadhiri messages
WRONG_BOOKING_WORDS = ("invalid", "not valid", "incorrect", "not found", "couldn't find", "could not find",
                       "unable to find", "unable to retrieve", "no booking", "does not match", "doesn't match",
                       "do not match", "don't match", "valid pnr", "valid booking", "valid last name",
                       "check your pnr", "check the pnr", "wrong")
_ERROR_TEXTS_JS = r"""
var out = [];
document.querySelectorAll('[role=alert], [class*=error], [class*=Error], [class*=toast], [class*=invalid],'
    + ' [class*=alert], [class*=snackbar], [class*=helper-text], [class*=validation]').forEach(function (e) {
  var r = e.getBoundingClientRect(), s = getComputedStyle(e);
  var t = (e.innerText || '').replace(/\s+/g, ' ').trim();
  if (t && t.length < 220 && r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none') out.push(t);
});
return out;
"""


def wrong_booking_text(driver) -> str:
    """PNR / Last Name thappu-nu IndiGo error kaattinaa adhoda text, illana ''."""
    try:
        texts = driver.execute_script(_ERROR_TEXTS_JS) or []
    except Exception:
        return ""
    for t in texts:
        low = t.lower()
        if "session" in low or "something went wrong" in low:
            continue  # idhu site problem, PNR thappu illa (retry aagum)
        if any(w in low for w in WRONG_BOOKING_WORDS):
            return t           
    return ""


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


def human_pause(min_delay: float = 0.5, max_delay: float = 1.6) -> None:
    time.sleep(random.uniform(min_delay, max_delay))


def _visible_clickable(driver, xpath: str, exclude: tuple = ()):
    """xpath match aagura visible element-oda button/link parent-ah return pannum."""
    for el in driver.find_elements(By.XPATH, xpath):
        try:
            if not el.is_displayed():
                continue
            parents = el.find_elements(
                By.XPATH, "./ancestor-or-self::*[self::button or self::a or @role='button'][1]")
            target = parents[0] if parents else el
            label = (target.text or "").lower()
            if any(x in label for x in exclude):
                continue
            return target
        except Exception:
            continue
    return None


def _find_bp_button_once(driver):
    """'Download Boarding Pass' button / link (passenger card-la). "…collect your boarding pass"
    maadhiri note / heading-ah button-nu edukka koodaadhu -> short label mattum (find_all maadhiri)."""
    buttons = find_all_boarding_pass_buttons(driver)
    return buttons[0] if buttons else None


_PAX_SECTION_RE = re.compile(r"passengers?\s+and\s+add-?ons", re.I)


def find_download_bp_link(driver, timeout: int = 15, grace: float = 2.5):
    """Itinerary 'Passengers and Add-ons'-la blue 'Download Boarding Pass' link (seekiram, oru check).
    Page load aagi passengers section vandhadhum grace seconds-kkulla link varalainaa None
    (Boarding Pass Not Available). Modify click pannaadhu; 'Download' illaadha 'Boarding Pass' text edukkaadhu."""
    end, ready_at = time.time() + timeout, None
    while time.time() < end:
        try:
            links = [b for b in find_all_boarding_pass_buttons(driver) if "download" in (b.text or "").lower()]
            if links:
                return links[0]
            if ready_at is None and _PAX_SECTION_RE.search(driver.find_element(By.TAG_NAME, "body").text or ""):
                ready_at = time.time()  # passengers section render aagiduchu
            if ready_at and time.time() - ready_at >= grace:
                return None
        except StaleElementReferenceException:
            pass
        except Exception:
            pass
        time.sleep(0.5)
    return None


def find_all_boarding_pass_buttons(driver) -> list:
    """Itinerary page-la irukkura ella "Boarding Pass" buttons (ovvoru journey-kkum onnu).

    Return trip / connecting flight-na neraya buttons irukkum. Page order-la return pannum.
    """
    found = []
    for el in driver.find_elements(By.XPATH, BOARDING_PASS_XPATH):
        try:
            if not el.is_displayed():
                continue
            parents = el.find_elements(
                By.XPATH, "./ancestor-or-self::*[self::button or self::a or @role='button'][1]")
            # Passenger card-la "Download Boarding Pass" underline link span/div-ah irukkalaam
            target = parents[0] if parents else el
            label = (target.text or "").strip().lower()
            if "web check" in label or len(label) > 40:  # heading / paragraph illa
                continue
            if any(driver.execute_script(
                    "return arguments[0].contains(arguments[1]) || arguments[1].contains(arguments[0]);",
                    target, f) for f in found):
                continue
            found.append(target)
        except Exception:
            continue
    return found


WEB_CHECKIN_XPATH = (f"//*[contains({_LOWER}, 'web check-in') or contains({_LOWER}, 'web checkin')"
                     f" or contains({_LOWER}, 'web check in')]")


# Modify keezha irukkura "Web Checkin" tile: <div class="tab-cta" data-button-code="webchkn">.
# Right side "WEB CHECK-IN / VIEW" card heading-ah click panna koodaadhu.
WEB_CHECKIN_TILE_CSS = "[data-button-code='webchkn']"
WEB_CHECKIN_TILE_XPATH = (f"//*[contains(@class, 'tab-cta')][.//*[contains({_LOWER}, 'web checkin')"
                          f" or contains({_LOWER}, 'web check-in')]]")


def _find_checkin_button_once(driver):
    for el in driver.find_elements(By.CSS_SELECTOR, WEB_CHECKIN_TILE_CSS):
        try:
            if el.is_displayed():
                return el
        except Exception:
            continue
    tile = _visible_clickable(driver, WEB_CHECKIN_TILE_XPATH)
    if tile is not None:
        return tile
    # Pazhaiya layout: button/link mattum (heading illa)
    for el in driver.find_elements(By.XPATH, WEB_CHECKIN_XPATH):
        try:
            if not el.is_displayed():
                continue
            parents = el.find_elements(
                By.XPATH, "./ancestor-or-self::*[self::button or self::a or @role='button'][1]")
            if parents and "view" not in (parents[0].text or "").lower():
                return parents[0]
        except Exception:
            continue
    return None


def find_web_checkin_button(driver, timeout: int = 20, click_modify: bool = True):
    """Itinerary page-la 'Web Check-in' button (Modify click panni). Kidaikkalana None."""
    return find_boarding_pass_button(driver, timeout, finder=_find_checkin_button_once,
                                     click_modify=click_modify)


GET_STARTED_TO_MODIFY_DELAY = 4  # Get Started-ku apram Modify click panna wait (seconds)
MODIFY_TO_CHECKIN_DELAY = 3      # Modify-ku apram Web Check-in button-ku wait (seconds)


def open_modify_for_checkin(driver):
    """Check-in flow: 4 sec wait -> Modify click -> 3 sec wait -> Web Check-in button return.
    Button kidaikkalana None."""
    print(f"  {GET_STARTED_TO_MODIFY_DELAY} seconds wait panni 'Modify' click pannuren...")
    time.sleep(GET_STARTED_TO_MODIFY_DELAY)
    if click_fresh(driver, lambda: _visible_clickable(driver, MODIFY_XPATH)):
        print(f"  'Modify' click aachu. {MODIFY_TO_CHECKIN_DELAY} seconds wait pannuren...")
    else:
        print("  'Modify' button kidaikkala, Web Check-in button-ah direct-ah thedaren...")
    time.sleep(MODIFY_TO_CHECKIN_DELAY)
    return find_web_checkin_button(driver, timeout=15, click_modify=False)


def find_boarding_pass_button(driver, timeout: int = 20, finder=None, click_modify: bool = True):
    """Itinerary page-la Boarding Pass button-ah kandupidikkum.

    IndiGo flow: Itinerary -> 'Modify' click -> 'Web Check-in' pakkathula (right side)
    Boarding Pass button varum. Button kidaikkalana None.
    finder       -> vera button thedanum-na (eg: Web Check-in).
    click_modify -> False-na Modify-ah click pannaadhu (already click aagirundhaa).
    """
    finder = finder or _find_bp_button_once
    end = time.time() + timeout
    modify_clicked = not click_modify
    while time.time() < end:
        btn = finder(driver)
        if btn is not None:
            return btn
        if finder is _find_bp_button_once and close_page_popups(driver):  # ad popup maraichaa
            continue
        if not modify_clicked:
            modify = _visible_clickable(driver, MODIFY_XPATH)
            if modify is not None:
                print("  'Modify' click pannuran...")
                try:
                    click_element(driver, modify)
                except StaleElementReferenceException:
                    time.sleep(1)  # page re-render aachu, adutha loop-la thirumba thedum
                    continue
                modify_clicked = True
                human_pause(1.5, 2.5)
                continue
        time.sleep(1)
    return None


def _finished_files(folder: str) -> list:
    return [
        os.path.join(folder, f) for f in os.listdir(folder)
        if not f.endswith((".crdownload", ".tmp"))
    ]


# Boarding pass-la name "LASTNAME/FIRSTNAME MR" format-la irukkum (eg: BABLANI/RAVINAVALRAI MR)
PASSENGER_NAME_RE = re.compile(
    r"\b([A-Z][A-Z'-]*)\s*/\s*([A-Z][A-Z' -]*?)\s+(?:MR|MRS|MS|MSTR|MISS|DR)\b")

# Ella text node-um space vechu join pannum (hidden / print-only text-um varum)
_ALL_TEXT_JS = """
var w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), out = [];
while (w.nextNode()) { out.push(w.currentNode.nodeValue); }
return out.join(' ');
"""


def passenger_name(driver) -> tuple | None:
    """Boarding pass page-la irundhu (first_name, last_name) edukkum. Kidaikkalana None."""
    texts = []
    try:
        texts.append(driver.execute_script(_ALL_TEXT_JS))
        for frame in driver.find_elements(By.TAG_NAME, "iframe"):  # print iframe-la irukkalaam
            try:
                driver.switch_to.frame(frame)
                texts.append(driver.execute_script(_ALL_TEXT_JS))
            finally:
                driver.switch_to.default_content()
    except Exception:
        pass
    for text in texts:
        m = PASSENGER_NAME_RE.search(" ".join(text.upper().split()))
        if m:
            return m.group(2).strip(), m.group(1).strip()
    return None


def _clean(part: str) -> str:
    """File name-ku: letters / numbers / space mattum, Title Case (eg: 'PRIYA DEVI' -> 'Priya Devi')."""
    return " ".join(re.sub(r"[^A-Za-z0-9]+", " ", part or "").split()).title()


def file_stem(name: tuple | None, pnr: str, sector_from: str = "") -> str:
    """File name format: <Full Name>_<PNR>_<Sector From>.

    eg: ('GIRISHCHAND', 'SANJIVA'), 'O6K18L', 'DXB' -> 'Girishchand Sanjiva_O6K18L_DXB'.
    Name / sector kidaikkalana adha vittudum (eg: 'O6K18L_DXB').
    """
    full = _clean(f"{name[0]} {name[1]}") if name else ""
    parts = [full, re.sub(r"[^A-Z0-9]", "", pnr.upper()), re.sub(r"[^A-Z]", "", (sector_from or "").upper())]
    return "_".join(p for p in parts if p) or "Boarding Pass"


# Excel rows-la irundhu: PNR -> [(first, last, phone), ...]. Same per-la rendu passengers irundhaa
# file name-la avanga mobile number last 5 digits serkka (web.py download-kku munnaadi set pannum).
PHONE_HINTS: dict = {}
SEAT_SEQ_RE = re.compile(r"SEAT\s+SEQ\s+([0-9]{1,3}[A-Z])\s+([0-9]{3})")


def pdf_seat_seq(path: str) -> tuple:
    """Boarding pass PDF-la (SEAT, SEQ) list -> idhu endha passenger-nu unique-aa (same per-na kooda)."""
    try:
        with open(path, "rb") as f:
            return tuple(sorted(set(SEAT_SEQ_RE.findall(" ".join(pdf_page_texts(f.read()))))))
    except Exception:
        return ()


def _phones_for(pnr: str, name: tuple | None) -> list:
    """Indha per-ulla Excel rows-oda phone numbers (last 5 digits), Excel order-la."""
    if not name:
        return []
    pax = "".join(re.findall(r"[A-Z]+", f"{name[0]} {name[1]}".upper()))
    out = []
    for first, last, phone in PHONE_HINTS.get(pnr.upper(), []):
        digits = re.sub(r"\D", "", phone or "")
        mine = "".join(re.findall(r"[A-Z]+", f"{first} {last}".upper()))
        mine_rev = "".join(re.findall(r"[A-Z]+", f"{last} {first}".upper()))
        if len(digits) >= 5 and pax in (mine, mine_rev) and digits[-5:] not in out:
            out.append(digits[-5:])
    return out


def save_with_name(path: str, name: tuple | None, pnr: str, sector_from: str = "") -> str:
    """File-ah SAVE_DIR/<Full Name>_<PNR>_<Sector From>.pdf-ah move pannum.

    SAVE_DIR = My Drive/Boarding Pass. Adhe passenger (same SEAT/SEQ) already save-na thirumba
    save pannaadhu. Same per, vera passenger (vera SEAT/SEQ)-na file name-la Excel mobile number
    last 5 digits serkkum: <Full Name>_<PNR>_<From>_<last5>.pdf (phone illana _2, _3 ...).
    Pudhu path return pannum.
    """
    os.makedirs(SAVE_DIR, exist_ok=True)
    stem = file_stem(name, pnr, sector_from)
    target = os.path.join(SAVE_DIR, f"{stem}.pdf")
    same_name = sorted(f for f in os.listdir(SAVE_DIR)
                       if f == f"{stem}.pdf" or re.fullmatch(re.escape(stem) + r"_\d+\.pdf", f))
    mine = pdf_seat_seq(path) if same_name else ()
    if same_name and (mine or name):
        for f in same_name:  # adhe passenger (same SEAT/SEQ) already save aagiduchu -> copy (_2, _3) podaadhu
            if (not mine and name) or pdf_seat_seq(os.path.join(SAVE_DIR, f)) == mine:
                os.remove(path)
                print(f"  Already saved, thirumba save pannala: {f}")
                return os.path.join(SAVE_DIR, f)
    if name and same_name:
        # Same per, vera passenger -> mobile number last 5 digits
        phones = _phones_for(pnr, name)
        used = {m.group(1) for f in same_name for m in [re.search(r"_(\d{5})\.pdf$", f)] if m}
        plain = os.path.join(SAVE_DIR, f"{stem}.pdf")
        if os.path.exists(plain) and len(phones) >= 2:
            # munnaadi save aanavar-kkum suffix (1st phone) -> rendu file-um pirinju theriyum
            first_free = next(p for p in phones if p not in used)
            os.replace(plain, os.path.join(SAVE_DIR, f"{stem}_{first_free}.pdf"))
            print(f"  Same name: {stem}.pdf -> {stem}_{first_free}.pdf")
            used.add(first_free)
        free = next((p for p in phones if p not in used), None)
        if free:
            target = os.path.join(SAVE_DIR, f"{stem}_{free}.pdf")
            shutil.move(path, target)
            print(f"  Same name, vera passenger -> mobile last 5 digits serthu saved: {target}")
            return target
    n = 2
    while os.path.exists(target):
        target = os.path.join(SAVE_DIR, f"{stem}_{n}.pdf")
        n += 1
    shutil.move(path, target)  # vera drive-ku move panna os.replace work aagaadhu
    print(f"  Boarding pass saved: {target}")
    return target


_save_with_name_drive = save_with_name


def save_with_name(path: str, name: tuple | None, pnr: str, sector_from: str = "") -> str:
    """Same as above + .env SERVER on -> the saved PDF is also uploaded to the server (bp_storage.py)."""
    refresh_save_dir()
    return bp_storage.after_save(_save_with_name_drive(path, name, pnr, sector_from))


FLIGHT_RE = re.compile(r"\b6E[\s-]*(\d{2,4})\b")


def pdf_page_texts(pdf_bytes: bytes) -> list:
    """PDF-oda ovvoru page text (UPPERCASE, single spaces)."""
    out = []
    for page in PdfReader(io.BytesIO(pdf_bytes)).pages:
        try:
            out.append(" ".join((page.extract_text() or "").upper().split()))
        except Exception:
            out.append("")
    return out


# Boarding pass stub: "DXB (T1) BLR (T2) FLIGHT DATE PNR" / "SHJ ATQ FLIGHT DATE PNR"
SECTOR_CODES_RE = re.compile(
    r"\b([A-Z]{3})(?:\s*\([^)]{0,6}\))?\s+([A-Z]{3})(?:\s*\([^)]{0,6}\))?\s+FLIGHT\s+DATE\b")
# Main boarding pass: "DUBAI (T1) TO BENGALURU (T2)"
SECTOR_CITY_RE = re.compile(r"([A-Z]+)(?:\s*\([^)]{0,6}\))?\s+TO\s+[A-Z]+")


def sector_from(texts: list) -> str:
    """Boarding pass-la irundhu From airport code (eg: 'DXB'). Code illana city name, illana ''."""
    for text in texts:
        m = SECTOR_CODES_RE.search(text)
        if m:
            return m.group(1)
    for text in texts:
        m = SECTOR_CITY_RE.search(text)
        if m:
            return m.group(1)
    return ""


def page_sectors(texts: list) -> list:
    """Ovvoru PDF page-oda (From, To) eg: ('DXB', 'BLR'). Sector illaadha page (blank / ad)
    munnaadi page-oda sector-ah edukkum (adhe boarding pass-oda 2nd page)."""
    out, last = [], None
    for text in texts:
        m = SECTOR_CODES_RE.search(text or "")
        if m:
            last = (m.group(1), m.group(2))
        out.append(last)
    return out


def sector_matches(found: tuple | None, wanted: str) -> bool:
    """found ('DXB', 'BLR') wanted 'DXB-BLR' / 'DXB' sector-oda match aagudhaa?"""
    frm, to = parse_sector(wanted)
    return bool(found) and found[0] == frm and (not to or found[1] == to)


def flights_in(texts: list) -> list:
    """Text-la irukkura IndiGo flight numbers ['6E2041', ...] (order maaraama, distinct)."""
    flights = []
    for text in texts:
        for m in FLIGHT_RE.finditer(text):
            flight = f"6E{m.group(1)}"
            if flight not in flights:
                flights.append(flight)
    return flights


def pdf_passenger_pages(pdf_bytes: bytes) -> list:
    """PDF-oda ovvoru page-layum irukkura passenger names [(first, last), ...] list.

    Boarding pass left-top-la "LASTNAME/FIRSTNAME MR" irukkum; adhe name stub-layum
    varum, adhanaala oru page-ku distinct names mattum.
    """
    out = []
    for text in pdf_page_texts(pdf_bytes):
        names = []
        for m in PASSENGER_NAME_RE.finditer(text):
            name = (m.group(2).strip(), m.group(1).strip())
            if name not in names:
                names.append(name)
        out.append(names)
    return out


def group_pages_by_passenger(page_names: list) -> dict:
    """{(first, last): [page indexes]} - passenger wise pages.

    Name illaadha page (eg: 2nd page-la ad / dangerous goods) munnaadi vandha
    passenger kooda serum. Mudhal passenger-ku munnaadi irukkura pages mudhal
    passenger kooda serum.
    """
    groups: dict = {}
    current: list = []
    leading: list = []
    for i, names in enumerate(page_names):
        if names:
            current = names
        if not current:
            leading.append(i)
            continue
        for name in current:
            groups.setdefault(name, []).append(i)
    if groups and leading:
        first = next(iter(groups))
        groups[first] = leading + groups[first]
    return groups


def save_boarding_passes(path: str, pnr: str, fallback_name: tuple | None = None,
                         seen: set | None = None, sector: str = "",
                         skipped: list | None = None) -> list:
    """Download aana PDF-ah passenger wise pirichu, ovvoru passenger-um tani
    SAVE_DIR/<Full Name>_<PNR>_<Sector From>.pdf-ah save pannum. Saved paths list return pannum.

    Oru passenger mattum (illa PDF-la name kidaikkala) -> full PDF oru file-ah.
    seen -> munnaadi save aana (name, flights) set; adhe boarding pass thirumba
            download aanaa skip pannum (duplicate varaadhu).
    sector  -> kuduthaa (eg: 'BLR-HYD') andha sector pages mattum save; matha sector
               boarding passes skip aagi, avanga sectors `skipped` list-la serum.
    """
    seen = seen if seen is not None else set()
    with open(path, "rb") as f:
        data = f.read()
    try:
        texts = pdf_page_texts(data)
        groups = group_pages_by_passenger(pdf_passenger_pages(data))
    except Exception as e:  # PDF read aagala -> pirikkaama save
        print(f"  PDF-la passenger names padikka mudiyala ({e}); full file-ah save pannuren.")
        texts, groups = [], {}

    if len(groups) <= 1:
        name = next(iter(groups), None) or fallback_name
        groups = {name: list(range(len(texts)))}
    else:
        print(f"  {len(groups)} passengers kandupidichen: "
              + ", ".join(f"{first} {last}" for first, last in groups))

    if sector and texts:
        # Neenga kudutha sector pages mattum (passenger-wise group-kkulla)
        sectors = page_sectors(texts)
        filtered = {}
        for name, pages in groups.items():
            # Indha passenger-oda flights (order-la, distinct). Connecting flight-na (AMD-HYD,
            # HYD-VGA) 'AMD-VGA' -> first From & end To compare panni rendu legs-um.
            segs = []
            for i in pages:
                if sectors[i] and sectors[i] not in segs:
                    segs.append(sectors[i])
            wanted = {segs[k] for k in sector_chain(segs, sector)}
            ok = lambda s: s in wanted
            keep = [i for i in pages if ok(sectors[i])]
            for i in pages:
                if sectors[i] and not ok(sectors[i]) and skipped is not None:
                    label = f"{sectors[i][0]}-{sectors[i][1]}"
                    if label not in skipped:
                        skipped.append(label)
            if keep:
                filtered[name] = keep
        if len(filtered) != len(groups) or any(len(filtered[k]) != len(groups[k]) for k in filtered):
            print(f"  Sector {sector} mattum save pannuren (matha sectors skip).")
        groups = filtered

    whole_file = len(groups) == 1 and len(next(iter(groups.values()))) == len(texts)
    reader = None if whole_file else PdfReader(io.BytesIO(data))
    saved = []
    for n, (name, pages) in enumerate(groups.items(), start=1):
        page_texts = [texts[i] for i in pages]
        flights = flights_in(page_texts)
        seats = tuple(sorted(set(SEAT_SEQ_RE.findall(" ".join(page_texts)))))
        key = (name, tuple(flights), seats)  # same per-na kooda SEAT/SEQ vera-na vera passenger
        if name and flights and key in seen:
            print(f"  {name[0]} {name[1]} {'/'.join(flights)} already saved, skip pannuren.")
            continue
        seen.add(key)
        origin = sector_from(page_texts)
        if whole_file:
            saved.append(save_with_name(path, name, pnr, origin))
            continue
        writer = PdfWriter()
        for i in pages:
            writer.add_page(reader.pages[i])
        part = f"{path}.part{n}.pdf"
        with open(part, "wb") as f:
            writer.write(f)
        saved.append(save_with_name(part, name, pnr, origin))
    if os.path.exists(path):
        os.remove(path)
    return saved


# ------------------------------------------------------------ Advertisement tabs ----

def is_indigo_url(url: str) -> bool:
    """goindigo.in (sub-domains serthu) URL-ah?"""
    m = re.match(r"https?://([^/:?#]+)", url or "", re.I)
    return bool(m) and (m.group(1).lower() == "goindigo.in" or m.group(1).lower().endswith(".goindigo.in"))


def _page_targets(driver) -> list:
    try:
        infos = driver.execute_cdp_cmd("Target.getTargets", {}).get("targetInfos", [])
    except Exception:
        return []
    return [t for t in infos if t.get("type") == "page"]


def close_ad_tabs(driver) -> int:
    """Advertisement tabs (goindigo.in illaadha http/https page) ellaathaiyum close pannum.
    Andha tab-kku switch pannaadhu (CDP moolama background-la close), IndiGo tab focus-laye
    irukkum. Close aana tabs count return pannum."""
    try:
        current = driver.current_window_handle
    except Exception:
        current = None
    closed = 0
    for t in _page_targets(driver):
        url, tid = t.get("url", ""), t.get("targetId")
        if tid == current or not re.match(r"https?://", url, re.I) or is_indigo_url(url):
            continue  # IndiGo tab / about:blank (innum load aagala) -> vittudum
        try:
            driver.execute_cdp_cmd("Target.closeTarget", {"targetId": tid})
            closed += 1
            print(f"  Advertisement tab close pannen: {url[:80]}")
        except Exception:
            pass
    if closed and current:
        try:  # Chrome vera tab-ah munnaadi kondu vandhirundhaa, IndiGo tab-ah thirumba front-ku
            driver.execute_cdp_cmd("Target.activateTarget", {"targetId": current})
        except Exception:
            pass
    return closed


def switch_to_new_indigo_tab(driver, handles_before: set) -> bool:
    """Pudhusa open aana tab goindigo.in-na mattum adhukku switch pannum (eg: boarding pass page).
    Ad tab-na close pannidum, switch aagaadhu. Switch aanaa True."""
    close_ad_tabs(driver)
    urls = {t.get("targetId"): t.get("url", "") for t in _page_targets(driver)}
    for handle in set(driver.window_handles) - set(handles_before):
        if is_indigo_url(urls.get(handle, "")):
            driver.switch_to.window(handle)
            return True
    return False


# IndiGo page-la irundhu vera site-ku window.open / target=_blank (ads) -> block.
# Ella pudhu page-layum (navigation-ku munnaadi) run aagum.
AD_POPUP_BLOCKER_JS = r"""
(function () {
  try { performance.setResourceTimingBufferSize(5000); } catch (e) {}  // debug: ellaa requests-um record
  function indigo(u) {
    try { var h = new URL(u, location.href).hostname; } catch (e) { return true; }
    return h === 'goindigo.in' || /\.goindigo\.in$/.test(h) || h === location.hostname;
  }
  var open = window.open;
  window.open = function (u) {
    if (u && !indigo(u)) { console.log('[automation] ad popup blocked:', u); return null; }
    return open.apply(this, arguments);
  };
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[target=_blank]') : null;
    if (a && a.href && !indigo(a.href)) { e.preventDefault(); console.log('[automation] ad link blocked:', a.href); }
  }, true);
})();
"""


# Page-kkulla vara advertisement popup (modal / overlay) -> adhoda X / Close / No thanks button
_CLOSE_POPUPS_JS = r"""
var WORDS = /^(?:×|✕|✖|x|close|no thanks|no, thanks|not now|maybe later|skip|dismiss|cancel)$/i;
var closed = 0;
function visible(e) {
  var r = e.getBoundingClientRect(), s = getComputedStyle(e);
  return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
}
document.querySelectorAll('[role=dialog], [aria-modal=true], [class*=modal], [class*=Modal], [class*=popup], '
    + '[class*=Popup], [class*=popover__content], [class*=offer], [class*=promo]').forEach(function (box) {
  if (!visible(box) || /print|download/i.test(box.className || '')) return;
  var btns = box.querySelectorAll('button, a, [role=button], span, i, div');
  for (var i = 0; i < btns.length; i++) {
    var b = btns[i], t = (b.innerText || '').replace(/\s+/g, ' ').trim();
    var label = (b.getAttribute('aria-label') || '') + ' ' + (b.getAttribute('title') || '');
    var cls = typeof b.className === 'string' ? b.className : '';
    var isClose = WORDS.test(t) || /close|dismiss/i.test(label) || (!t && /(^|[\s_-])(close|cross)([\s_-]|$)|icon-close/i.test(cls));
    if (isClose && visible(b)) { b.click(); closed++; break; }
  }
});
return closed;
"""


def close_page_popups(driver) -> int:
    """Page-la theriyura advertisement popups-ai (modal / offer box) X / Close / No thanks moolama close.
    Evlo close aachu-nu return."""
    try:
        n = int(driver.execute_script(_CLOSE_POPUPS_JS) or 0)
        if n:
            print(f"  Advertisement popup close pannen ({n})")
            time.sleep(0.8)
        return n
    except Exception:
        return 0


def install_ad_blocker(driver) -> None:
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": AD_POPUP_BLOCKER_JS})
    except Exception:
        pass


def click_element(driver, element) -> None:
    """Normal click (page-oda click handlers ellam run aagum); mudiyalana JS click.

    Element stale aana StaleElementReferenceException raise aagum (caller thirumba thedanum).
    Click-ku apram advertisement tab open aagirundhaa close pannum.
    """
    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
    human_pause(0.5, 1.0)
    try:
        element.click()
    except StaleElementReferenceException:
        raise
    except Exception:
        driver.execute_script("arguments[0].click();", element)
    time.sleep(0.3)
    close_ad_tabs(driver)


def click_fresh(driver, finder, attempts: int = 4) -> bool:
    """finder() moolama element-ah ovvoru dhadavaiyum pudhusa thedi click pannum.

    Page re-render aagi element stale aana, thirumba thedi retry pannum.
    Element kidaikkalana False.
    """
    for _ in range(attempts):
        element = finder()
        if element is None:
            return False
        try:
            click_element(driver, element)
            return True
        except StaleElementReferenceException:
            print("  Element stale aachu, thirumba thedi click pannuren...")
            time.sleep(1)
    return False


def on_boarding_pass_page(driver) -> bool:
    """Boarding pass page (goindigo.in/checkin/print.html) la irukkoma?"""
    try:
        url = driver.current_url.lower()
    except Exception:
        return False
    return "/checkin/print" in url or "boarding-pass" in url or "boardingpass" in url


def boarding_pass_loaded(driver, pnr: str) -> bool:
    """print.html-la unmaiyaana boarding pass render aagiducha?

    Itinerary page-um PNR + Seat kaattum, adhanaala URL print page-ah irukkanum,
    "Your Itinerary" text irukka koodaadhu, error toast irukka koodaadhu.
    """
    if not on_boarding_pass_page(driver) or error_shown(driver):
        return False
    try:
        upper = driver.find_element(By.TAG_NAME, "body").text.upper()
    except Exception:
        return False
    return pnr.upper() in upper and "YOUR ITINERARY" not in upper


SELECT_ALL_XPATH = f"//*[{_LOWER}='select all' or {_LOWER}='select all passengers']"

# Passenger checkbox-ah mattum tick pannum (name + MR/MRS..., illa "passenger" text pakkathula).
# Marketing / terms checkbox-ah thodaadhu.
_SELECT_PASSENGERS_JS = """
var n = 0;
document.querySelectorAll('input[type=checkbox]').forEach(function (cb) {
    if (cb.checked || cb.disabled) { return; }
    var box = cb.closest('label, li, tr, [role=row], div');
    var t = box ? (box.innerText || '').toUpperCase() : '';
    if (/AGREE|TERMS|CONSENT|OFFER|SUBSCRIBE|WHATSAPP|SMS|EMAIL/.test(t)) { return; }
    if (/\\b(MR|MRS|MS|MSTR|MISS|DR)\\b|PASSENGER|SELECT ALL/.test(t)) { cb.click(); n++; }
});
return n;
"""


def select_all_passengers(driver) -> None:
    """Boarding pass page-la passenger select option irundhaa ellaaraiyum select pannum.

    "Select All" button/checkbox irundhaa adha click; illana ovvoru unchecked
    passenger checkbox-um tick. Option illana onnum pannaadhu.
    """
    try:
        select_all = _visible_clickable(driver, SELECT_ALL_XPATH)
        if select_all is not None:
            print("  'Select All' passengers click pannuren...")
            click_element(driver, select_all)
            human_pause(0.8, 1.5)
        ticked = driver.execute_script(_SELECT_PASSENGERS_JS)
        if ticked:
            print(f"  {ticked} passenger checkbox(es) tick pannen.")
            human_pause(0.8, 1.5)
    except Exception as e:
        print(f"  Passenger select pannumbodhu problem ({e}), continue pannuren.")


def save_boarding_pass_pdf(driver, download_dir: str, before: set) -> str:
    """Boarding pass page-la keela irukkura 'Download' click pannum.

    Andha Download, Chrome Print dialog-ah open pannum. Chrome --kiosk-printing mode-la
    "Save as PDF" default-ah irukkradhaala, dialog varaama PDF direct-ah download_dir-la
    save aagum (automatic-ah "Print" click panna maadhiri). Adhu nadakkalana, page-ah
    driver.print_page() moolama PDF-ah save pannuvom.
    """
    # Chrome download-ah indha folder-ku allow pannum (prefs miss aanaalum work aaga)
    try:
        driver.execute_cdp_cmd("Page.setDownloadBehavior",
                               {"behavior": "allow", "downloadPath": download_dir})
    except Exception:
        pass

    close_page_popups(driver)  # boarding pass page-la ad popup irundhaa close
    select_all_passengers(driver)
    close_page_popups(driver)

    def find_download():
        return (_visible_clickable(driver, DOWNLOAD_EXACT_XPATH)
                or _visible_clickable(driver, DOWNLOAD_XPATH, exclude=("app",)))

    # Batch mode (ore Chrome, pala tabs): kiosk "Save as PDF" ellaa tabs-kkum ore folder ->
    # oru neram oru tab mattum print (print_lock), andha folder-la vandha pudhu PDF indha booking-kku.
    print_lock = getattr(driver, "print_lock", None) or contextlib.nullcontext()
    watch_dir = getattr(driver, "shared_download_dir", None) or download_dir
    with print_lock:
        watch_before = set(_finished_files(watch_dir)) | (before if watch_dir == download_dir else set())
        print("  'Download' click -> Print -> Save as PDF (automatic)...")
        if not click_fresh(driver, find_download):
            print("  'Download' button kidaikkala, page-ah PDF-ah save pannuren...")
        else:
            for _ in range(30):
                time.sleep(1)
                new_files = [f for f in set(_finished_files(watch_dir)) - watch_before
                             if os.path.getsize(f) > 0]
                if new_files:
                    time.sleep(1)  # file write mudiya
                    found = max(new_files, key=os.path.getmtime)
                    if watch_dir != download_dir:  # shared folder-la irundhu indha booking folder-ku
                        os.makedirs(download_dir, exist_ok=True)
                        target = os.path.join(download_dir, f"print_{int(time.time() * 1000)}.pdf")
                        shutil.move(found, target)
                        found = target
                    return found
            print("  Print PDF varala, page-ah PDF-ah save pannuren...")
    human_pause(1.0, 2.0)  # barcode / images load aaga

    # "Looking for more benefits?" maadhiri popup / floating elements PDF-la vara koodaadhu
    driver.execute_script("""
        document.querySelectorAll('body *').forEach(function (el) {
            var pos = getComputedStyle(el).position;
            if (pos === 'fixed' || pos === 'sticky') { el.style.display = 'none'; }
        });
    """)

    options = PrintOptions()
    options.background = True  # barcode, colours ellam PDF-la varanum
    path = os.path.join(download_dir, "boarding_pass.pdf")
    with open(path, "wb") as f:
        f.write(base64.b64decode(driver.print_page(options)))
    return path


def _wait_for_boarding_pass(driver, pnr: str, download_dir: str, before: set,
                            windows_before: set, seconds: int):
    """seconds varaikkum wait pannum. Return: file path | "error" (toast vandhuchu) | None (timeout)."""
    end = time.time() + seconds
    while time.time() < end:
        # 1) Direct PDF download aagiducha?
        new_files = set(_finished_files(download_dir)) - before
        if new_files:
            return max(new_files, key=os.path.getmtime)

        # 2) Pudhu IndiGo tab open aachaa? -> adhukku switch (ad tab-na close, switch illa)
        if switch_to_new_indigo_tab(driver, windows_before):
            windows_before |= set(driver.window_handles)

        # 3) Adhe tab-la print.html open aagi boarding pass render aagiducha?
        if boarding_pass_loaded(driver, pnr):
            human_pause(1.5, 2.5)
            return save_boarding_pass_pdf(driver, download_dir, before)

        if on_boarding_pass_page(driver) and error_shown(driver):
            return "error"
        time.sleep(1)
    return None


def _names_in(text: str) -> list:
    """Text-la irukkura distinct passenger names [(first, last), ...]."""
    names = []
    for m in PASSENGER_NAME_RE.finditer(" ".join((text or "").upper().split())):
        name = (m.group(2).strip(), m.group(1).strip())
        if name not in names:
            names.append(name)
    return names


def visible_passenger(driver) -> tuple | None:
    """Screen-la ippo theriyura boarding pass-oda passenger (first, last)."""
    try:
        names = _names_in(driver.find_element(By.TAG_NAME, "body").text)
    except Exception:
        return None
    return names[0] if names else None


def passengers_in_dom(driver) -> list:
    """Page-la (hidden slides / tabs serthu) irukkura ella passenger names."""
    try:
        return _names_in(driver.execute_script(_ALL_TEXT_JS))
    except Exception:
        return []


# Screen-la theriyura, chinna text-oda element (tab / list item / dropdown option),
# andha passenger-oda first + last name rendum irukkanum. Clickable parent-ah return pannum.
_PASSENGER_TAB_JS = """
var first = arguments[0], last = arguments[1], best = null;
document.querySelectorAll('body *').forEach(function (el) {
    var t = (el.innerText || '').toUpperCase().replace(/\\s+/g, ' ').trim();
    if (!t || t.length > 80 || t.indexOf(last) < 0 || t.indexOf(first) < 0) { return; }
    var r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right < 0 || r.left > innerWidth) { return; }
    if (!best || best.contains(el)) { best = el; }   // deepest match
});
if (!best) { return null; }
return best.closest('button, a, [role=tab], [role=button], [role=option], li, label, [onclick]') || best;
"""

# Carousel "Next" / "›" arrow (download / share / close buttons illa).
_NEXT_JS = """
var out = null;
document.querySelectorAll('button, a, [role=button], [aria-label], [class*=next], [class*=arrow]').forEach(function (el) {
    if (out) { return; }
    var r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.right < 0 || r.left > innerWidth) { return; }
    var cls = typeof el.className === 'string' ? el.className : '';
    var s = [el.getAttribute('aria-label'), el.title, cls, el.innerText].join(' ').toLowerCase();
    if (/download|share|mail|whatsapp|print|close|prev|left|back/.test(s)) { return; }
    if (/\\bnext\\b|chevron-right|arrow-right|right-arrow|forward|\\u203a|\\u276f|^\\s*>\\s*$/.test(s)) { out = el; }
});
return out;
"""


def dump_page_for_debug(driver, pnr: str) -> None:
    """Boarding pass page-oda HTML + screenshot-ah downloads/debug-la save pannum
    (IndiGo page structure maarina / passengers miss aanaa paakka)."""
    try:
        folder = os.path.join(DOWNLOAD_ROOT, "debug")
        os.makedirs(folder, exist_ok=True)
        stem = os.path.join(folder, f"{pnr.upper()}_{time.strftime('%Y%m%d_%H%M%S')}")
        with open(stem + ".html", "w", encoding="utf-8") as f:
            f.write(driver.page_source)
        driver.save_screenshot(stem + ".png")
        print(f"  Debug: boarding pass page saved -> {stem}.html / .png")
    except Exception:
        pass


def switch_to_passenger(driver, name: tuple) -> bool:
    """Andha passenger tab / list item-ah click panni, screen-la avanga boarding pass varra
    varaikkum wait pannum."""
    try:
        target = driver.execute_script(_PASSENGER_TAB_JS, name[0].upper(), name[1].upper())
        if target is None:
            return False
        click_element(driver, target)
    except Exception:
        return False
    for _ in range(8):
        time.sleep(1)
        if visible_passenger(driver) == name:
            return True
    return False


def click_next_passenger(driver, done: set) -> bool:
    """Carousel Next arrow click panni pudhu passenger vandhaa True."""
    before = visible_passenger(driver)
    try:
        target = driver.execute_script(_NEXT_JS)
        if target is None:
            return False
        click_element(driver, target)
    except Exception:
        return False
    for _ in range(6):
        time.sleep(1)
        if not on_boarding_pass_page(driver):  # thappaana Next -> vera page-ku poyiduchu
            driver.back()
            human_pause(2.0, 3.0)
            return False
        now = visible_passenger(driver)
        if now and now != before and now not in done:
            return True
    return False


def download_other_passengers(driver, download_dir: str, seen: set, save) -> list:
    """Boarding pass page-la ippo theriyura passenger download aanadhukku apram,
    matha passengers-ah (tabs / list / Next arrow moolama) onnu onna kaatti download pannum.

    IndiGo Download screen-la theriyura passenger boarding pass-ah mattum PDF-ah tharudhu,
    adhanaala ovvoru passenger-kkum tani-ah switch panni download pannanum.
    """
    saved = []
    for _ in range(12):  # oru PNR-la max 9 passengers + konjam margin
        done = {key[0] for key in seen}
        remaining = [n for n in passengers_in_dom(driver) if n not in done]
        switched = None
        for name in remaining:
            if switch_to_passenger(driver, name):
                switched = name
                break
        if not remaining:
            break  # page-la vera passenger name illa -> Next arrow thedave vendaam
        if switched is None and click_next_passenger(driver, done):
            switched = visible_passenger(driver)
        if switched is None:
            if remaining:
                print("  Page-la innum passengers irukkanga, aana avangala open panna mudiyala: "
                      + ", ".join(f"{f} {l}" for f, l in remaining))
            break
        print(f"  Adutha passenger: {switched[0]} {switched[1]}")
        human_pause(1.5, 2.5)
        before = set(_finished_files(download_dir))
        new_files = save(save_boarding_pass_pdf(driver, download_dir, before))
        if not new_files:  # adhe boarding pass thirumba vandhuchu -> mudinjuduchu
            break
        saved += new_files
    return saved


class BoardingPassNotAvailable(Exception):
    """Itinerary-la 'Download Boarding Pass' link illa / andha sector-kku boarding pass illa.
    IndiGo status (failure illa) -> retry pannaadhu, 'Boarding Pass Not Available'."""


class BoardingPassBlocked(Exception):
    """Boarding pass button irukku, aana IndiGo print page automated browser-la load aagala."""


def download_boarding_pass(driver, button, download_dir: str, pnr: str, index: int = 0,
                           seen: set | None = None, explore_others: bool = True,
                           sector: str = "", skipped: list | None = None) -> list:
    """'Download Boarding Pass' click panni boarding pass-ah PDF-ah save pannum.

    PNR-la ella passengers-um, ovvoruthar-kum tani <First>_<Last>.pdf. Saved paths list return pannum.

    Flow:
      1. Click -> file download / print.html-la boarding pass render aagura varaikkum wait.
      2. "Something went wrong" vandha -> oru dhadava mattum reload.
      3. Innum error-na -> BoardingPassBlocked raise pannum. IndiGo server automated
         browser-ku boarding pass data kudukkala; thirumba thirumba try panna block
         innum strong aagum, adhanaala adhukku mela retry pannaadhu.
    """
    os.makedirs(download_dir, exist_ok=True)
    before = set(_finished_files(download_dir))
    windows_before = set(driver.window_handles)

    print(f"  Boarding Pass button click panna {BOARDING_PASS_CLICK_DELAY} seconds wait pannuren...")
    time.sleep(BOARDING_PASS_CLICK_DELAY)
    # Wait-ku apram page re-render aagi button stale aagirukkalaam -> pudhusa thedi click
    first = [button]
    def find_bp():
        if first:
            return first.pop()
        buttons = find_all_boarding_pass_buttons(driver)
        if len(buttons) > index:
            return buttons[index]
        return find_boarding_pass_button(driver, timeout=10) if index == 0 else None
    if not click_fresh(driver, find_bp):
        raise RuntimeError("The Boarding Pass button disappeared from the page before it could be clicked.")

    seen = seen if seen is not None else set()

    def save(outcome):
        return save_boarding_passes(outcome, pnr, visible_passenger(driver) or passenger_name(driver),
                                    seen=seen, sector=sector, skipped=skipped)

    def save_all(outcome):
        # Mudhal passenger, appuram page-la irukkura matha passengers
        files = save(outcome)
        if on_boarding_pass_page(driver):
            dump_page_for_debug(driver, pnr)
            if explore_others:
                files += download_other_passengers(driver, download_dir, seen, save)
        return files

    outcome = _wait_for_boarding_pass(driver, pnr, download_dir, before, windows_before, 30)
    if outcome not in (None, "error"):
        return save_all(outcome)

    print("  Boarding pass page error. Oru dhadava reload panni paakkuren...")
    close_error_toast(driver)
    human_pause(2.0, 3.0)
    driver.refresh()
    outcome = _wait_for_boarding_pass(driver, pnr, download_dir, before, windows_before, 25)
    if outcome not in (None, "error"):
        return save_all(outcome)

    raise BoardingPassBlocked(
        "The boarding pass could not be downloaded — the IndiGo site showed a \"Something went wrong\" error."
    )


BACKGROUND_FLAGS = (  # pala tabs / windows ore neram odumbodhu background tab slow aaga koodaadhu
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
)


CONNECTION_RETRIES = 3  # chromedriver connection drop aanaa oru command-ai evlo dhadava thirumba anuppanum


def _driver_process_dead(driver) -> bool:
    """chromedriver.exe process close / crash aagiduchaa."""
    proc = getattr(getattr(driver, "service", None), "process", None)
    try:
        return proc is not None and proc.poll() is not None
    except Exception:
        return False


def harden_driver_connection(driver) -> None:
    """Selenium click / type / script (POST) commands-ai connection drop aanaa retry pannaadhu:
    "('Connection aborted.', ConnectionResetError(10054, ...))" vandhu mottha booking-um fail aagum.
    Pazhaya keep-alive connection reset aanaa (chromedriver innum odittu irukku) pudhu connection-la
    adhe command-ai thirumba anuppum. chromedriver-e close aagirundhaa udane raise (web.py pudhu
    Chrome-la retry pannum)."""
    conn = getattr(driver, "command_executor", None)
    original = getattr(conn, "_request", None)
    if original is None or getattr(original, "_hardened", False):
        return

    def _request(method, url, body=None):
        for attempt in range(1, CONNECTION_RETRIES + 1):
            try:
                return original(method, url, body=body)
            except (urllib3.exceptions.ProtocolError, urllib3.exceptions.NewConnectionError,
                    ConnectionError) as e:
                if attempt == CONNECTION_RETRIES or _driver_process_dead(driver):
                    raise ChromeConnectionLost(
                        "Lost connection to Chrome (chromedriver closed)" if _driver_process_dead(driver)
                        else f"Lost connection to Chrome after {CONNECTION_RETRIES} tries") from e
                print(f"  Chrome connection reset ({e.__class__.__name__}); command thirumba anuppuren "
                      f"({attempt + 1}/{CONNECTION_RETRIES})...")
                time.sleep(0.5 * attempt)

    _request._hardened = True
    conn._request = _request


class ChromeConnectionLost(RuntimeError):
    """chromedriver-oda connection poyiduchu (retry pannium varala)."""


HIDDEN_RECT = dict(x=-32000, y=-32000, width=1400, height=950)   # screen-kku veliya (theriyaadhu)


def chrome_hidden() -> bool:
    """Settings -> 5. Background Mode ON-aa? (Chrome screen-la theriyaama off-screen-la odum)"""
    try:
        import automation
        return str(automation.settings().get("chrome.hidden", "0")) == "1"
    except Exception:
        return False


def hide_window(driver) -> None:
    try:
        driver.set_window_rect(**HIDDEN_RECT)
    except Exception:
        pass


def create_chrome(download_dir: str, batch: bool = False):
    """Undetected Chrome open pannum (kiosk print -> Save as PDF -> download_dir).
    batch=True -> pala bookings ore Chrome-la parallel-ah (background throttling off,
    page load 'eager')."""
    download_dir = os.path.abspath(download_dir)
    os.makedirs(download_dir, exist_ok=True)
    options = uc.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    # Print dialog varaama, "Save as PDF" moolama automatic-ah download_dir-la save aagum
    options.add_argument("--kiosk-printing")
    # Window screen-ku periya-ah open aanaa keezha irukkura fixed bar (eg: check-in "Next")
    # screen-kku veliya pogum -> eppavum maximize
    hidden = chrome_hidden()
    if hidden:  # Background Mode: window screen-kku veliya, but normal Chrome (print / IndiGo ellaam same)
        options.add_argument("--window-position=-32000,-32000")
        options.add_argument("--window-size=1400,950")
        for flag in BACKGROUND_FLAGS:
            options.add_argument(flag)
    else:
        options.add_argument("--start-maximized")
    if batch:
        for flag in BACKGROUND_FLAGS:
            options.add_argument(flag)
        options.page_load_strategy = "eager"  # driver.get() DOM ready-la return (lock seekiram free)
    options.add_experimental_option("prefs", {
        "printing.print_preview_sticky_settings.appState": json.dumps({
            "recentDestinations": [{"id": "Save as PDF", "origin": "local", "account": ""}],
            "selectedDestinationId": "Save as PDF",
            "version": 2,
            "isHeaderFooterEnabled": False,
            "isCssBackgroundEnabled": True,  # barcode, colours ellam PDF-la varanum
        }),
        "savefile.default_directory": download_dir,
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "plugins.always_open_pdf_externally": True,  # PDF-ah tab-la open pannaama direct download
    })

    print("Chrome (Undetected) open pannuran...")
    major = chrome_major_version()
    driver_exe = ensure_chromedriver(major)
    try:
        driver = uc.Chrome(options=options, use_subprocess=True, version_main=major,
                           driver_executable_path=driver_exe)
    except Exception as e:
        if "unexpectedly exited" in str(e) or isinstance(e, FileNotFoundError):
            # Antivirus (eScan maadhiri) chromedriver.exe-ai quarantine / terminate pannidichu
            driver_dir = (os.path.dirname(driver_exe) if driver_exe else
                          os.path.join(os.environ.get("APPDATA", ""), "undetected_chromedriver"))
            raise RuntimeError(
                "Antivirus blocked chromedriver.exe (eScan quarantines it). Add an exclusion in your antivirus "
                f"for {driver_dir} and try again.") from e
        raise
    harden_driver_connection(driver)  # chromedriver connection reset (10054) aanaa command-ai thirumba anuppum
    # Selenium default 300 sec page load wait -> IndiGo page slow-aa irundhaa 5 nimisham hang
    driver.set_page_load_timeout(45)
    if hidden:
        hide_window(driver)
    else:
        try:
            driver.maximize_window()  # --start-maximized work aagalana-um
        except Exception:
            pass
    install_ad_blocker(driver)  # IndiGo page-la irundhu ad popup tabs open aaga vidaadhu
    return driver


STEP = threading.local()   # web.py indha thread-kku cb set pannum -> IndiGo-la ippo enna step-nu page-la kaattum


def step(text: str) -> None:
    cb = getattr(STEP, "cb", None)
    if cb:
        try:
            cb(text)
        except Exception:
            pass


def open_booking(driver, pnr: str, last_name: str, wait_for_enter: bool = False,
                 on_manual_needed=None, download_dir: str | None = None,
                 keep_open: bool = True, purpose: str = "boarding_pass") -> dict:
    """Already open-la irukkura Chrome / tab-la My Bookings: PNR + Last Name type ->
    Get Started -> booking open -> Modify -> Boarding Pass / Web Check-in button check.
    Chrome-ah close pannaadhu. result["driver"] = driver (button irundhaa, keep_open=True)."""
    result = {"boarding_pass_available": None, "file": None, "url": None, "message": ""}
    wait = WebDriverWait(driver, 20)
    moved = False
    for attempt in range(1, MAX_ATTEMPTS + 1):
        print(f"Attempt {attempt}/{MAX_ATTEMPTS}...")
        step("Opening IndiGo 'My Bookings' page" + (f" (try {attempt} of {MAX_ATTEMPTS})" if attempt > 1 else ""))
        try:
            driver.get(BOOKING_URL)
            wait.until(lambda d: d.execute_script("return document.readyState") == "complete")
        except TimeoutException:  # ads / trackers load aagala; form irundhaa podhum
            driver.execute_script("window.stop();")
        human_pause(2.5, 4.0)
        accept_cookies(driver)

        try:
            pnr_field = wait.until(EC.element_to_be_clickable(PNR_INPUT_SELECTOR))
            step(f"Typing PNR {pnr} and Last Name {last_name}")
            pnr_field.click()
            pnr_field.send_keys(Keys.CONTROL, "a", Keys.DELETE)
            human_pause(0.2, 0.5)
            human_type(pnr_field, pnr)

            last_name_field = wait.until(EC.element_to_be_clickable(LAST_NAME_INPUT_SELECTOR))
            last_name_field.click()
            last_name_field.send_keys(Keys.CONTROL, "a", Keys.DELETE)
            human_pause(0.2, 0.5)
            human_type(last_name_field, last_name)

            human_pause(0.5, 1.0)

            get_started_btn = wait.until(EC.element_to_be_clickable(GET_STARTED_BUTTON_SELECTOR))
            step("Clicking Get Started — waiting for the booking to open")
            get_started_btn.click()
        except StaleElementReferenceException:
            # Page type pannumbodhe re-render aagiduchu -> page reload panni thirumba try
            print("  Form re-render aagiduchu (stale element). Page reload panni thirumba try pannuren...")
            human_pause(2.0, 3.0)
            continue

        # Booking load aagudha nu 8 seconds wait panni check pannum
        wrong = ""
        for _ in range(8):
            time.sleep(1)
            if is_booking_success(driver):
                moved = True
                break
            if error_shown(driver):
                break
            wrong = wrong_booking_text(driver)
            if wrong:
                break

        if wrong and not moved:
            # PNR / Last Name thappu -> thirumba try panni / manual wait panni use illa
            print(f"\nWrong PNR / Last Name: {wrong}")
            dump_page_for_debug(driver, pnr)
            result["wrong_booking"] = True
            result["message"] = wrong
            return result

        if moved:
        # Undetected Chromedriver Options setup (Bot detection bypass & download prefs)
            break

        # Error toast vandha close panni auto-reclick try pannum
        if error_shown(driver):
            print("  'Session expired' toast detect aachu. Auto-dismiss panni re-click pannuran...")
            close_error_toast(driver)
            human_pause(2.0, 3.0)
            try:
                get_started_btn.click()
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

    if not moved:
        print("\n" + "=" * 60)
        print("Automatic ha open aagala.")
        print("Ippo Chrome browser open-la dhaan irukku. Neengale manual-ah browser-la")
        print("PNR & Last Name / Email type panni 'Get Started' click pannunga.")
        print("=" * 60)
        print("Waiting for itinerary to open in browser (up to 2 minutes)...")
        if on_manual_needed:
            on_manual_needed()
        try:
            WebDriverWait(driver, 120).until(lambda d: is_booking_success(d))
            moved = True
        except Exception:
            result["message"] = "The booking page could not be opened (site error / session expired). Please try again later."
            if wait_for_enter:
                input("\nBrowser ah close panna Enter press pannunga...")
            return result

    human_pause(1.5, 3.0)

    print("\nBooking details page open aachu!")
    step("Booking page opened")
    print("Current URL:", driver.current_url)
    result["url"] = driver.current_url

    if purpose == "checkin":
        # --- 4 sec -> Modify -> 3 sec -> "Web Check-in" button irukka nu check pannum ---
        step("Clicking Modify — looking for the Web Check-in button")
        ci_button = open_modify_for_checkin(driver)
        result["checkin_available"] = ci_button is not None
        if ci_button is None:
            # Already check-in aagirundhaa Boarding Pass button irukkum
            result["boarding_pass_available"] = _find_bp_button_once(driver) is not None
            print("\nWeb Check-in Not Available")
        else:
            print("\nWeb Check-in is Available")
            if keep_open:
                result["driver"] = driver
                result["download_dir"] = download_dir
        if wait_for_enter:
            input("\nBrowser ah close panna Enter press pannunga...")
        return result

    # --- "Download Boarding Pass" button irukka nu check pannum ---
    step("Looking for the Download Boarding Pass link")
    bp_button = find_download_bp_link(driver)  # blue "Download Boarding Pass" link (seekiram check)
    if bp_button is None and has_segment_tabs(driver):
        # Connecting flight: 1st segment tab-la link illana-um matha leg-la irukkalaam -> leg-wise check
        bp_button = True
    if bp_button is None:
        result["boarding_pass_available"] = False
        result["message"] = "No Download Boarding Pass link on the itinerary yet"
        dump_page_for_debug(driver, pnr)  # downloads/debug-la page (eppadi irundhuchu-nu paakka)
        print("\nBoarding Pass Not Available")
    else:
        # Modify varaikkum mattum; Boarding Pass button-ah click pannaadhu
        result["boarding_pass_available"] = True
        print("\nBoarding Pass is Available")
        if keep_open:
            # Chrome-ah close pannaama vechu, web page button click-ku wait pannum
            result["driver"] = driver
            result["download_dir"] = download_dir

    if wait_for_enter:
        input("\nBrowser ah close panna Enter press pannunga...")
    return result



def get_booking_status(pnr: str, last_name: str, wait_for_enter: bool = True,
                       on_manual_needed=None, download_dir: str | None = None,
                       keep_open: bool = False, purpose: str = "boarding_pass") -> dict:
    """Pudhu Chrome open panni open_booking() run pannum (CLI / tani-booking).

    keep_open=True       -> button irundhaa Chrome-ah close pannaadhu; result["driver"]-la kudukkum.
    purpose="checkin"    -> Boarding Pass-ku badhila 'Web Check-in' button-ah check pannum.
    """
    download_dir = os.path.abspath(download_dir or os.path.join(os.path.dirname(__file__), "downloads", pnr))
    driver = create_chrome(download_dir)
    result = {}
    try:
        result = open_booking(driver, pnr, last_name, wait_for_enter, on_manual_needed,
                              download_dir, keep_open, purpose)
        return result
    finally:
        if "driver" not in result:
            driver.quit()


def back_to_itinerary(driver, main_window: str) -> None:
    """Boarding pass page-la irundhu itinerary page-ku thirumba pogum.

    Boarding pass pudhu tab-la open aagirundhaa andha tab-ah close pannum; adhe
    tab-na browser Back.
    """
    try:
        handles = driver.window_handles
        if main_window not in handles and handles:
            main_window = handles[0]  # IndiGo main tab-ai maathiduchu -> irukkura tab-ai main-aa
        if driver.current_window_handle != main_window and len(handles) > 1:
            driver.close()  # boarding pass tab (kadaisi window illa-na mattum close)
    except Exception:
        pass
    driver.switch_to.window(main_window)
    if on_boarding_pass_page(driver):
        close_error_toast(driver)
        try:
            driver.back()
        except TimeoutException:  # page full-ah load aagala; itinerary content podhum
            driver.execute_script("window.stop();")
    human_pause(3.0, 4.0)


def open_boarding_pass(driver, pnr: str, download_dir: str, sector: str = "") -> list:
    """Already open-la irukkura Chrome-la PNR-oda ELLA boarding passes-um download pannum.

    - Ovvoru journey-kkum (return trip / connecting flight) tani "Boarding Pass"
      button irukkum -> ellaathaiyum onnu onna click panni download.
    - Ovvoru download-layum ella passengers-um -> passenger wise tani file.
    Saved PDF paths list return pannum. Chrome close aagaadhu.
    """
    # Munnaadi try panni print page-la nikkudhu na, itinerary-ku back pōvom
    if on_boarding_pass_page(driver):
        close_error_toast(driver)
        driver.back()
        human_pause(3.0, 4.0)

    main_window = driver.current_window_handle
    button = find_download_bp_link(driver)
    if button is None:
        dump_page_for_debug(driver, pnr)
        raise BoardingPassNotAvailable("No 'Download Boarding Pass' link on the IndiGo itinerary — "
                                       "the boarding pass is not generated yet (web check-in may be pending)")
    total = max(1, len(find_all_boarding_pass_buttons(driver)))
    if total > 1:
        print(f"  {total} 'Download Boarding Pass' links irukku (ovvoru passenger / journey-kkum),"
              " ellaathaiyum download pannuren.")

    saved, seen, errors, skipped = [], set(), [], []
    for index in range(total):
        if index > 0:
            back_to_itinerary(driver, main_window)
            find_boarding_pass_button(driver, timeout=20)  # Modify thirumba click aaganum-na
            buttons = find_all_boarding_pass_buttons(driver)
            if len(buttons) <= index:
                errors.append(f"journey {index + 1}: Boarding Pass button kidaikkala")
                continue
            button = buttons[index]
        print(f"\n  Boarding pass {index + 1}/{total}...")
        try:
            saved += download_boarding_pass(driver, button, download_dir, pnr, index,
                                            seen=seen, explore_others=total == 1,
                                            sector=sector, skipped=skipped)
        except Exception as e:
            if index == 0 and total == 1:
                raise
            print(f"  Journey {index + 1} download aagala: {e}")
            errors.append(f"journey {index + 1}: {e}")

    # Kadaisi boarding pass-ku apram back pōga thevai illa (Chrome close aagidum) -> udane return
    if not saved and sector and skipped:
        raise BoardingPassNotAvailable(f"No boarding pass for sector {sector}. "
                                  f"This booking's boarding passes are for: {', '.join(skipped)}")
    if not saved:
        raise BoardingPassBlocked("No boarding pass could be downloaded. " + "; ".join(errors))
    if errors:
        print("  Sila journeys miss aachu: " + "; ".join(errors))
    return saved


# ------------------------------------------------ Sector-wise boarding pass (itinerary legs) ----
# Itinerary page order: ".flight-details__content-segment" (From -> To header) oru journey-ai aarambikkum.
# Adhukku apram varra ".passenger-details__button" (connecting flight segment tabs, eg "AMD - HYD")
# and "Download Boarding Pass" buttons andha journey-oda.
_ITIN_JOURNEYS_JS = r"""
var marks = document.querySelectorAll('.flight-details__content-segment, .passenger-details__button');
var out = [];
marks.forEach(function (e) {
  if (e.classList.contains('flight-details__content-segment')) {
    var c = Array.prototype.map.call(e.querySelectorAll('.flight-departure-code'), function (x) { return x.innerText.trim(); });
    out.push({from: c[0] || '', to: c[c.length - 1] || '', tabs: []});
  } else if (out.length) {
    out[out.length - 1].tabs.push((e.innerText || '').replace(/\s+/g, ' ').trim());
  }
});
return out;
"""
_JOURNEY_TAB_JS = r"""
var j = arguments[0], k = arguments[1], cur = -1, n = -1, found = null;
document.querySelectorAll('.flight-details__content-segment, .passenger-details__button').forEach(function (e) {
  if (e.classList.contains('flight-details__content-segment')) { cur++; n = -1; }
  else if (cur === j) { n++; if (n === k) found = e; }
});
return found;
"""
# arguments[0] element -> endha journey-kkulla (munnaadi evlo content-segment headers)
_JOURNEY_OF_JS = r"""
var el = arguments[0], idx = -1;
document.querySelectorAll('.flight-details__content-segment').forEach(function (s, i) {
  if (s.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) idx = i;
});
return idx;
"""


def itinerary_journeys(driver) -> list:
    try:
        return driver.execute_script(_ITIN_JOURNEYS_JS) or []
    except Exception:
        return []


def itinerary_legs(driver) -> list:
    """Ellaa legs: [{"journey": j, "tab": k|None, "from": "AMD", "to": "HYD"}, ...] (page order).
    Connecting flight journey-na ovvoru segment tab-um oru leg; illana journey-ae oru leg."""
    legs = []
    for j, jr in enumerate(itinerary_journeys(driver)):
        if jr.get("tabs"):
            for k, t in enumerate(jr["tabs"]):
                codes = re.findall(r"\b[A-Z]{3}\b", t)
                if len(codes) >= 2:
                    legs.append({"journey": j, "tab": k, "from": codes[0], "to": codes[-1]})
        elif jr.get("from") and jr.get("to"):
            legs.append({"journey": j, "tab": None, "from": jr["from"], "to": jr["to"]})
    return legs


def select_legs(legs: list, sector: str) -> list:
    """Neenga kudutha sector-kku endha legs:
      1) Neraa match (BLR-AMD / AMD-VGA journey or leg)
      2) Connecting: First From & Last To (AMD-MAA = AMD-BLR + BLR-MAA)
    Sector illana ellaa legs-um."""
    if not sector:
        return legs
    idx = sector_chain([(l["from"], l["to"]) for l in legs], sector)
    return [legs[i] for i in idx]


def _leg_links(driver, journey: int) -> list:
    """Indha journey keezha theriyura 'Download Boarding Pass' links (ippo active tab-la)."""
    out = []
    for b in find_all_boarding_pass_buttons(driver):
        try:
            if "download" in (b.text or "").lower() and driver.execute_script(_JOURNEY_OF_JS, b) == journey:
                out.append(b)
        except Exception:
            continue
    return out


_CARD_NAME_JS = """
var w = arguments[0].closest('.passenger-detail__wrapper, .passenger-details');
var n = w && w.querySelector('.passenger-details__top-section__full-name');
return n ? n.textContent.trim() : '';
"""
_TITLE_RE = re.compile(r"^(?:mr|mrs|ms|miss|mstr|master|dr)\.?\s+", re.I)


def link_passenger_name(driver, link) -> str:
    """'Download Boarding Pass' link irukkura passenger card-oda per (Mr./Ms. illaama), eg 'Binal patel'."""
    try:
        return _TITLE_RE.sub("", driver.execute_script(_CARD_NAME_JS, link) or "").strip()
    except Exception:
        return ""


def _wanted_links(driver, links: list, only) -> list:
    """only (card per -> True/False) kuduthaa andha passengers links mattum. Per kidaikkaadha card-ai vidaadhu."""
    if only is None:
        return links
    out = []
    for link in links:
        name = link_passenger_name(driver, link)
        if not name or only(name):
            out.append(link)
    return out


def _open_leg(driver, leg: dict) -> list:
    """Leg-oda journey / segment tab-ai active pannittu andha leg links return (seekiram, oru check)."""
    if leg["tab"] is not None:
        tab = driver.execute_script(_JOURNEY_TAB_JS, leg["journey"], leg["tab"])
        if tab is not None and "active" not in (tab.get_attribute("class") or ""):
            click_element(driver, tab)
            time.sleep(1.5)
    links = []
    for _ in range(4):  # tab maarina apram cards render aaga konjam neram
        links = _leg_links(driver, leg["journey"])
        if links:
            break
        time.sleep(0.5)
    return links


# IndiGo itinerary-oda print section: ovvoru passenger-kkum ovvoru sector row + chip ("No show", "Flown" ...)
_SECTOR_CHIPS_JS = r"""
var out = [];
document.querySelectorAll('.print-passenger-row').forEach(function (row) {
  var b = row.querySelector('b.print-passenger-col');
  if (!b) return;
  var chip = b.querySelector('.print-sector-chip');
  var ct = chip ? (chip.textContent || '').replace(/\s+/g, ' ').trim() : '';
  var sec = (b.textContent || '').replace(ct, '').replace(/\s+/g, '').trim().toUpperCase();
  if (/^[A-Z]{3}-[A-Z]{3}$/.test(sec)) out.push([sec, ct]);
});
return out;
"""


def sector_reason(driver, sector: str) -> str:
    """Indha sector-kku IndiGo kaattura reason chip (eg 'No show'); ellaarukkum illana '(2 of 3 passengers)'."""
    try:
        rows = [(s, c) for s, c in (driver.execute_script(_SECTOR_CHIPS_JS) or []) if s == sector.upper()]
    except Exception:
        return ""
    chips = [c for _, c in rows if c]
    if not chips:
        return ""
    names = list(dict.fromkeys(chips))
    text = " / ".join(names)
    return text if len(chips) == len(rows) else f"{text} ({len(chips)} of {len(rows)} passengers)"


def download_by_sector(driver, pnr: str, download_dir: str, sector: str = "", only=None, on_saved=None) -> tuple:
    """on_saved(files, sector, done, total) = ovvoru boarding pass save aanadhum udane (page live update).
    only = card per -> bool: kuduthaa download aagaadha passengers (andha cards) links mattum click.
    Itinerary-la neenga kudutha sector keezha irukkura 'Download Boarding Pass' links-ai mattum
    check panni download. Connecting flight (AMD-MAA = AMD-BLR + BLR-MAA)-na ovvoru leg-um tani-aa:
    link irukkura leg download, illaadha leg 'Not Available'.
    Return: (saved_paths, legs_report) -- legs_report = [{"sector": "AMD-BLR", "status": "saved" |
    "already" | "not_available" | "error", "files": [...], "message": ...}]."""
    close_page_popups(driver)
    legs = itinerary_legs(driver)
    if not legs:  # pazhaya / vera page structure -> munnaadi maadhiri
        paths = open_boarding_pass(driver, pnr, download_dir, sector)
        return paths, [{"sector": sector or "all", "status": "saved", "files": paths, "message": ""}]
    chosen = select_legs(legs, sector)
    if not chosen:
        found = ", ".join(f"{l['from']}-{l['to']}" for l in legs)
        raise BoardingPassNotAvailable(f"Sector {sector} is not in this booking. Sectors: {found}")
    print("  Sector legs: " + ", ".join(f"{l['from']}-{l['to']}" for l in chosen))

    main_window = driver.current_window_handle
    saved, report, seen = [], [], set()
    for li, leg in enumerate(chosen):
        name = f"{leg['from']}-{leg['to']}"
        if li:
            back_to_itinerary(driver, main_window)
        all_links = _open_leg(driver, leg)
        links = _wanted_links(driver, all_links, only)
        if only is not None and all_links:
            print(f"  {name}: download aagaadha passengers mattum: {len(links)}/{len(all_links)} links")
        if not links:
            reason = sector_reason(driver, name)
            print(f"  {name}: 'Download Boarding Pass' link illa -> Not Available" + (f" ({reason})" if reason else ""))
            report.append({"sector": name, "status": "not_available", "files": [], "reason": reason,
                           "message": "Boarding Pass Not Available" + (f" — {reason}" if reason
                                                                       else " — no Download Boarding Pass link yet")})
            continue
        leg_files, errors = [], []
        for i in range(len(links)):
            try:
                if i:
                    back_to_itinerary(driver, main_window)
                    links = _wanted_links(driver, _open_leg(driver, leg), only)
                    if len(links) <= i:
                        break
                print(f"\n  {name}: boarding pass {i + 1}/{len(links)}...")
                # only kuduthaa matha passengers-ai thedi download panna koodaadhu (explore_others illa)
                new = download_boarding_pass(driver, links[i], download_dir, pnr, i, seen=seen,
                                             explore_others=len(links) == 1 and only is None,
                                             sector=name, skipped=[])
                leg_files += new
                if on_saved and new:
                    try:
                        on_saved(list(new), name, i + 1, len(links))
                    except Exception as cb_err:  # page update fail aanaalum download nikkaadhu
                        print(f"  {name}: live update aagala ({cb_err})")
            except Exception as e:
                print(f"  {name}: download aagala ({e})")
                errors.append(str(e))
        leg_files = list(dict.fromkeys(leg_files))
        saved += leg_files
        if leg_files:
            report.append({"sector": name, "status": "saved", "files": leg_files,
                           "message": f"{len(leg_files)} boarding pass{'es' if len(leg_files) > 1 else ''} saved"})
        else:
            report.append({"sector": name, "status": "error", "files": [],
                           "message": "Download failed: " + ("; ".join(errors) or "no file")})
    return list(dict.fromkeys(saved)), report


def has_segment_tabs(driver) -> bool:
    """Itinerary-la connecting flight segment tabs irukkaa (active tab-la link illana-um matha leg-la irukkalaam)."""
    try:
        return bool(driver.find_elements(By.CSS_SELECTOR, ".passenger-details__button"))
    except Exception:
        return False


# -------------------------------------------------------------- Web Check-in ----

# "Check-in closed" / "Web check-in is closed" / "check-in has closed" / "closed for check-in"
# Already web check-in aagiduchu: "For any flight modification proceed with Undo check-in" maadhiri
CHECKED_IN_RE = re.compile(
    r"undo\s*check[- ]?in|already\s+(?:web\s+)?check(?:ed)?[- ]?in|you\s+are\s+(?:already\s+)?checked[- ]?in"
    r"|check[- ]?in\s+(?:is\s+|has\s+been\s+)?(?:completed|successful|done)", re.I)
CHECKIN_CLOSED_RE = re.compile(
    r"check[- ]?in\s+(?:window\s+)?(?:is\s+|has\s+|was\s+)?(?:now\s+|already\s+|been\s+)*closed"
    r"|closed\s+for\s+(?:web\s+)?check[- ]?in", re.I)
_TIME_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\s*(?:hrs|hours|am|pm)?\b", re.I)
_DATE_RE = re.compile(
    r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s*(?:\d{4})?"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?"
    r"|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", re.I)
_HOURS_BEFORE_RE = re.compile(r"\b\d{1,3}\s*(?:hrs|hours|hour|hr|mins|minutes)\s+(?:before|prior)", re.I)
# Check-in page-la check-in panna mudiyum-nu kaattura words
CHECKIN_OPEN_WORDS = ("select passenger", "select all passengers", "start check-in", "check-in now",
                      "check in now", "proceed to check", "dangerous goods", "restricted articles")


def _page_text(driver) -> str:
    try:
        return driver.find_element(By.TAG_NAME, "body").text
    except Exception:
        return ""


def checkin_opens_at(text: str) -> tuple | None:
    """Check-in open aagura time sentence irundhaa (label, sentence). eg:
    'Web check-in opens at 10:30 hrs on 20 Nov 2026' -> ('Opens 20 Nov 2026 10:30 hrs', <sentence>).
    """
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    for s in sentences:
        low = s.lower()
        if "open" not in low or "app" in low.split("open")[-1][:6]:  # "Open in app" illa
            continue
        date, tm, before = _DATE_RE.search(s), _TIME_RE.search(s), _HOURS_BEFORE_RE.search(s)
        if not (date or tm or before):
            continue
        if date or tm:
            label = "Opens " + " ".join(m.group(0).strip(" ,.") for m in (date, tm) if m)
        else:
            label = "Opens " + before.group(0) + " departure"
        return label, " ".join(s.split())[:200]
    return None


def classify_checkin_page(text: str, url: str = "") -> tuple | None:
    """Web Check-in click panna apram varra page text / URL-ah vechu:
    ("closed", label, msg) | ("opens", label, msg) | ("available", label, msg) | None (innum theriyala).
    """
    if not text.strip():
        return None
    m = CHECKIN_CLOSED_RE.search(text)
    if m:
        start = max(0, text.rfind("\n", 0, m.start()) + 1)
        line = text[start:text.find("\n", m.end()) if "\n" in text[m.end():] else len(text)]
        return "closed", "Checkin Closed", " ".join(line.split())[:200]
    opens = checkin_opens_at(text)
    low, url = text.lower(), (url or "").lower()
    on_checkin_url = ("checkin" in url or "check-in" in url) and "itinerary" not in url
    can_check_in = on_checkin_url or any(w in low for w in CHECKIN_OPEN_WORDS)
    # Specific date / time irundhaa adhu dhaan open aagura time. "48 hours before departure"
    # maadhiri general info line-ah, check-in panna mudiyaadha page-la mattum edukkum.
    specific_time = opens is not None and not opens[0].endswith("before departure")
    if opens and (specific_time or not can_check_in):
        return "opens", opens[0], opens[1]
    if can_check_in:
        return "available", "Web Checkin Available", "Web check-in is open for this booking"
    return None


# IndiGo check-in page (mf-web-checkin-v2): active journey card-la irundhu details
_JOURNEY_JS = r"""
var card = document.querySelector('.wc-flight-checkin');
if (!card) { return null; }
function t(sel) { var e = card.querySelector(sel); return e ? (e.innerText || '').replace(/\s+/g, ' ').trim() : ''; }
function first(sel) { var e = card.querySelector(sel); return e ? (e.innerText || '').trim() : ''; }
var btn = null;
card.querySelectorAll('button').forEach(function (b) { if (/check\s*-?\s*in/i.test(b.innerText || '')) { btn = b; } });
return {
  date: t('.wc-flight-checkin__container__pnr .date'),
  flight: t('.flight-number'),
  dep_time: first('.wc-flight-checkin__journey-detail__from > span'),
  from: t('.wc-flight-checkin__journey-detail__from .airport-code'),
  arr_time: first('.wc-flight-checkin__journey-detail__to > span'),
  to: t('.wc-flight-checkin__journey-detail__to .airport-code'),
  pax: t('.pax-main'),
  closes: t('.checkin-closes'),
  status: t('.webcheckin-infoalert'),
  passengers: Array.prototype.map.call(card.querySelectorAll('.wc-passenger-selection__item h3'),
                                       function (e) { return (e.innerText || '').trim(); }),
  checkin_button: btn ? !(btn.disabled || /disabled/.test(btn.className)) : null
};
"""
JOURNEY_TABS_CSS = ".flight-journey-tab-container__outer"


def journey_state(j: dict) -> tuple:
    """Oru journey-oda (state, label): ("open", "Web Checkin Available") | ("opens", "Opens ...")
    | ("closed", "Checkin Closed") | ("unknown", <status text>)."""
    status = " ".join((j.get("status") or "").split())
    low = status.lower()
    if CHECKED_IN_RE.search(status):  # eg: "Web Check-in For any flight modification proceed with Undo check-in"
        return "checked", "Already Checked In Successfully"
    if CHECKIN_CLOSED_RE.search(status) or re.search(r":\s*closed\b", low) or low.endswith("closed"):
        return "closed", "Checkin Closed"
    if re.search(r"\b(now open|is open|are open|is now open)\b", low) or j.get("checkin_button"):
        return "open", "Web Checkin Available"
    opens = checkin_opens_at(status)
    if opens:
        return "opens", opens[0]
    m = re.search(r"\bopens?\b\s*(?:on|at|in|from)?\s*:?\s*(.+)", status, re.I)
    if m:
        return "opens", ("Opens " + m.group(1).strip(" .:"))[:60]
    return "unknown", "Check Manually"  # IndiGo-oda full text j["status"]-la (page-la / remarks-la varum)


def read_checkin_journeys(driver) -> list:
    """Check-in page-la ella journey tabs-um onnu onna click panni details list return pannum."""
    journeys, seen = [], set()
    key = lambda d: (d.get("flight"), d.get("date"), d.get("from"), d.get("to"))
    tabs = driver.find_elements(By.CSS_SELECTOR, JOURNEY_TABS_CSS)
    for i in range(max(1, len(tabs))):
        data = None
        if tabs:
            try:
                tab = driver.find_elements(By.CSS_SELECTOR, JOURNEY_TABS_CSS)[i]
                if tab.get_attribute("aria-selected") != "true":
                    click_element(driver, tab)
                    for _ in range(6):  # journey card pudhu flight-ku maara wait
                        time.sleep(1)
                        data = driver.execute_script(_JOURNEY_JS)
                        if data and key(data) not in seen:
                            break
                    time.sleep(1)  # status / passengers render aaga
            except Exception:
                pass
        data = driver.execute_script(_JOURNEY_JS)
        if not data or key(data) in seen:
            continue
        seen.add(key(data))
        data["state"], data["label"] = journey_state(data)
        if not (data.get("from") and data.get("to")) and tabs:
            label = tabs[i].get_attribute("aria-label") or ""
            data["from"] = data.get("from") or label
        journeys.append(data)
    return journeys


def summarize_journeys(journeys: list) -> tuple:
    """Ella journeys-um vechu row status: (state, label, message)."""
    states = [j["state"] for j in journeys]
    if "open" in states:
        state, label = "available", "Web Checkin Available"
    elif "opens" in states:
        state, label = "opens", next(j["label"] for j in journeys if j["state"] == "opens")
    elif "checked" in states and all(s in ("checked", "closed") for s in states):
        state, label = "checked", "Already Checked In Successfully"
    elif states and all(s == "closed" for s in states):
        state, label = "closed", "Checkin Closed"
    else:
        state, label = "unknown", "Check Manually"
    # Puriyaadha status-na IndiGo page-la irukkura exact text
    message = " | ".join(f"{j.get('from', '')} → {j.get('to', '')}: "
                         f"{(j.get('status') or j['label']) if j['state'] in ('unknown', 'checked') else j['label']}"
                         for j in journeys)
    return state, label, message


# Check-in card-la: Check-in button, "Select all" box, ovvoru passenger box
_CHECKIN_BUTTON_JS = r"""
var card = document.querySelector('.wc-flight-checkin'), btn = null;
if (!card) { return null; }
card.querySelectorAll('button').forEach(function (b) { if (/check\s*-?\s*in/i.test(b.innerText || '')) { btn = b; } });
return btn;
"""
_BUTTON_ENABLED_JS = "return !!arguments[0] && !arguments[0].disabled && !/disabled/.test(arguments[0].className);"
# Box = checkbox input / role=checkbox, illana header / passenger row-la irukkura svg box container
_SELECT_ALL_BOX_JS = r"""
var sec = document.querySelector('.wc-passenger-selection__header-section');
if (!sec) { return null; }
return sec.querySelector('input[type=checkbox], [role=checkbox]')
    || (sec.querySelector('svg') && sec.querySelector('svg').parentElement) || sec;
"""
_PASSENGER_BOXES_JS = r"""
// "Auto Check-in Scheduled" passengers-ai thodaadhu (checkbox illa; li click panna "Select Seat" link poyidum)
return Array.prototype.filter.call(document.querySelectorAll('.wc-passenger-selection__item'), function (li) {
    return !li.querySelector('.checkin-scheduled') && !/auto\s*check-?\s*in\s*scheduled/i.test(li.innerText || '');
}).map(function (li) {
    return li.querySelector('input[type=checkbox], [role=checkbox]')
        || (li.querySelector('svg') && li.querySelector('svg').parentElement) || li;
});
"""
# Check-in page: evlo passengers "Auto Check-in Scheduled" (IndiGo already check-in schedule pannidichu)
_AUTO_CHECKIN_JS = r"""
var items = document.querySelectorAll('.wc-flight-checkin .wc-passenger-selection__item');
var sched = Array.prototype.filter.call(items, function (li) {
    return li.querySelector('.checkin-scheduled') || /auto\s*check-?\s*in\s*scheduled/i.test(li.innerText || '');
});
return [sched.length, items.length];
"""
AUTO_CHECKIN_SCHEDULED = "scheduled"  # select_passengers_and_click_checkin ok value: ellaarum auto check-in
GROUP_CHECKIN_SIZE = 4   # ore PNR-la neraya per irundhaa: ore dhadava 4 per mattum check-in (Select all illa)
# Innum check-in aagaadha passengers-oda checkbox (already check-in / Auto Check-in Scheduled -> checkbox illa)
_OPEN_PAX_BOXES_JS = r"""
var items = document.querySelectorAll('.wc-flight-checkin .wc-passenger-selection__item');
if (!items.length) items = document.querySelectorAll('.wc-passenger-selection__item');
var out = [];
Array.prototype.forEach.call(items, function (li) {
    if (li.querySelector('.checkin-scheduled') || /auto\s*check-?\s*in\s*scheduled/i.test(li.innerText || '')) return;
    var cb = li.querySelector('[role=checkbox]');
    if (cb) out.push(cb);
});
return out;
"""


def select_first_passengers(driver, limit: int = GROUP_CHECKIN_SIZE) -> tuple:
    """Check-in page-la mudhal `limit` passengers mattum tick (matha ellaarum untick). IndiGo default-aa
    ellaaraiyum tick pannirukkum, adhanaala ovvoru box-um sari paakkum. Return (selected, open_total)."""
    total = 0
    for _ in range(3):   # click-kku apram page re-render aagum -> thirumba paarthu sari pannum
        boxes = driver.execute_script(_OPEN_PAX_BOXES_JS) or []
        total = len(boxes)
        wrong = False
        for i, cb in enumerate(boxes):
            want = i < limit
            try:
                on = (cb.get_attribute("aria-checked") or "").lower() == "true"
            except Exception:
                wrong = True
                break
            if on != want:
                click_element(driver, cb)
                time.sleep(0.6)
                wrong = True
        if not wrong:
            break
        time.sleep(1)
    boxes = driver.execute_script(_OPEN_PAX_BOXES_JS) or []
    picked = sum(1 for cb in boxes if (cb.get_attribute("aria-checked") or "").lower() == "true")
    return picked, total


def auto_checkin_status(driver) -> tuple:
    """(Auto Check-in Scheduled passengers, mottham passengers) - check-in page active journey-la."""
    try:
        sched, total = driver.execute_script(_AUTO_CHECKIN_JS) or (0, 0)
        return int(sched), int(total)
    except Exception:
        return 0, 0
_NEXT_PAGE_SUMMARY_JS = r"""
var out = [];
document.querySelectorAll('h1, h2, h3, .skyplus-heading').forEach(function (h) {
    var r = h.getBoundingClientRect(), t = (h.innerText || '').replace(/\s+/g, ' ').trim();
    if (t && r.width && r.height && out.indexOf(t) < 0 && out.length < 3) { out.push(t); }
});
return out.join(' · ');
"""


def parse_sector(sector: str) -> tuple:
    """'BLR-HYD' / 'blr to hyd' / 'BLR → HYD' / 'BLRHYD' / 'BLR' -> ('BLR', 'HYD') / ('BLR', '')."""
    text = (sector or "").upper()
    codes = re.findall(r"[A-Z]{3}", re.sub(r"\bTO\b", " ", text))
    if not codes and len(re.sub(r"[^A-Z]", "", text)) == 6:
        letters = re.sub(r"[^A-Z]", "", text)
        codes = [letters[:3], letters[3:]]
    return (codes[0] if codes else "", codes[1] if len(codes) > 1 else "")


def sector_chain(segments: list, sector: str) -> list:
    """Connecting flight: segments [('AMD','HYD'), ('HYD','VGA')] -la sector 'AMD-VGA'-kku
    first From = AMD, kadaisi To = VGA-nu thodarndhu pora legs indexes ([0, 1]).
    Direct match ('AMD-HYD') -> [0]. 'AMD' mattum -> From = AMD leg. Kidaikkalana []."""
    frm, to = parse_sector(sector)
    segs = [((s[0] or "").upper(), (s[1] or "").upper()) if s else ("", "") for s in segments]
    if not frm:
        return []
    for i, (f, t) in enumerate(segs):  # 1) direct: oru flight-laye From & To
        if f == frm and (not to or t == to):
            return [i]
    for i, (f, t) in enumerate(segs):  # 2) connecting: First-la From, End-la To (naduvula maarum)
        if f != frm:
            continue
        legs, cur = [i], t
        for k in range(i + 1, len(segs)):
            if segs[k][0] != cur:
                if segs[k] == segs[legs[-1]]:  # adhe leg-oda innoru page (2nd page / stub)
                    continue
                break
            legs.append(k)
            cur = segs[k][1]
            if cur == to:
                return legs
    return []


def match_journey(journeys: list, sector: str):
    """Check-in page journeys-la user kudutha sector-oda journey index (illana None).
    'BLR' mattum kuduthaa From = BLR journey. Connecting flight (AMD-HYD + HYD-VGA) -kku
    'AMD-VGA' kuduthaa first & end compare panni, first leg (AMD-HYD) index."""
    legs = sector_chain([(j.get("from"), j.get("to")) for j in journeys], sector)
    return legs[0] if legs else None


def _checkin_button_enabled(driver) -> bool:
    btn = driver.execute_script(_CHECKIN_BUTTON_JS)
    return bool(btn) and bool(driver.execute_script(_BUTTON_ENABLED_JS, btn))


def select_passengers_and_click_checkin(driver, pnr: str, journeys: list, sector: str = "",
                                       limit: int = 0, info: dict | None = None) -> tuple:
    """Web Checkin Available journey-la passenger boxes tick panni 'Check - in' click pannum.
    sector kuduthaa (eg: 'BLR-HYD') andha journey mattum. Adhukku mela (seat / consent)
    pogaadhu. Return: (ok, message)."""
    if sector:
        target = match_journey(journeys, sector)
        if target is None:
            return False, f"Sector {sector} not found in this booking"
        if journeys[target].get("state") != "open":
            return False, f"{sector}: {journeys[target].get('label')}"
    else:
        target = next((i for i, j in enumerate(journeys) if j.get("state") == "open"), None)
    if target is None:
        return False, "No journey is open for web check-in"
    j = journeys[target]
    sector = f"{j.get('from', '')} → {j.get('to', '')}"

    # Open journey tab-ah select pannum (vera tab active-ah irundhaa)
    tabs = driver.find_elements(By.CSS_SELECTOR, JOURNEY_TABS_CSS)
    for tab in tabs:
        try:
            spans = [s.text.strip() for s in tab.find_elements(By.TAG_NAME, "span")]
            if spans[:2] == [j.get("from"), j.get("to")] and tab.get_attribute("aria-selected") != "true":
                click_element(driver, tab)
                time.sleep(3)
        except Exception:
            continue

    # Ellaa passengers-um "Auto Check-in Scheduled" -> IndiGo already check-in pannidichu (success)
    sched, total_pax = auto_checkin_status(driver)
    if total_pax and sched == total_pax:
        dump_page_for_debug(driver, f"{pnr}_auto_checkin")
        msg = (f"{sector}: Auto Check-in Scheduled for all {total_pax} passenger{'s' * (total_pax != 1)} — "
               "boarding pass will be generated 4 hrs before departure and sent to the registered e-mail")
        print("  " + msg)
        return AUTO_CHECKIN_SCHEDULED, msg

    # 1a) Group (limit-ai vida adhiga per): mudhal `limit` per mattum tick, matha ellaarum untick
    open_boxes = driver.execute_script(_OPEN_PAX_BOXES_JS) or []
    if limit and len(open_boxes) > limit:
        picked, open_total = select_first_passengers(driver, limit)
        print(f"  Group check-in: {open_total} passengers left, ticking only the first {limit} ({picked} ticked)")
        if info is not None:
            info.update(selected=picked, open_total=open_total, remaining=max(0, open_total - picked))
        if picked != min(limit, open_total):
            dump_page_for_debug(driver, f"{pnr}_group_select")
            return False, f"{sector}: could not tick only {limit} passengers ({picked} ticked of {open_total})"
    elif info is not None:
        info.update(selected=len(open_boxes), open_total=len(open_boxes), remaining=0)
    # 1) Boxes: Check-in button disabled-na mattum tick pannum (tick aanadha untick pannaama)
    if not _checkin_button_enabled(driver):
        print("  Passenger boxes tick pannuren (Select all)...")
        box = driver.execute_script(_SELECT_ALL_BOX_JS)
        if box is not None:
            click_element(driver, box)
            time.sleep(1.5)
        if not _checkin_button_enabled(driver):  # Select all work aagala -> ovvoru passenger box
            for b in driver.execute_script(_PASSENGER_BOXES_JS) or []:
                click_element(driver, b)
                time.sleep(0.8)
            time.sleep(1)
    else:
        print("  Passenger boxes already tick aagi irukku.")
    if not _checkin_button_enabled(driver):
        dump_page_for_debug(driver, f"{pnr}_checkin_select")
        return False, f"{sector}: passengers could not be selected (Check-in button stayed disabled)"

    # 2) Check - in button click
    print("  'Check - in' button click pannuren...")
    url_before = driver.current_url
    btn = driver.execute_script(_CHECKIN_BUTTON_JS)
    click_element(driver, btn)
    next_page = ""
    for _ in range(20):  # adutha page / popup varra varaikkum
        time.sleep(1)
        close_ad_tabs(driver)
        try:
            if driver.current_url != url_before or not driver.execute_script(_CHECKIN_BUTTON_JS):
                time.sleep(3)  # page content render aaga
                break
        except Exception:
            pass
    try:
        next_page = driver.execute_script(_NEXT_PAGE_SUMMARY_JS) or ""
    except Exception:
        pass
    dump_page_for_debug(driver, f"{pnr}_checkin_clicked")
    message = f"{sector}: passengers selected and Check-in clicked"
    if next_page:
        message += f". Next page: {next_page[:120]}"
    print("  " + message)
    return True, message


# Add-ons page (Step 1/4) keezha bar-la irukkura "Next" button. Top-la irukkura
# "Next : Seat Selection" text button illa, adhanaala exact "Next" text button mattum.
_ADDONS_NEXT_JS = r"""
var found = null;
document.querySelectorAll('button, a, [role=button]').forEach(function (b) {
    var t = (b.innerText || '').replace(/\s+/g, ' ').trim().toLowerCase();
    var r = b.getBoundingClientRect();
    if (t === 'next' && r.width && r.height) { found = b; }  // kadaisi match = keezha bar
});
return found;
"""
_STEP_JS = r"""
var m = (document.body.innerText || '').match(/Step\s*\d+\s*\/\s*\d+/i);
return m ? m[0] : '';
"""
# Seat Selection Next-kku apram varra popup: "Select Seat" / "Skip Seat" -> Skip Seat
_SKIP_SEAT_JS = r"""
var found = null;
document.querySelectorAll('button, a, [role=button]').forEach(function (b) {
    var t = (b.innerText || '').replace(/\s+/g, ' ').trim().toLowerCase();
    var r = b.getBoundingClientRect();
    if (/^skip\s*(the\s*)?seats?(\s*selection)?$/.test(t) && r.width && r.height) { found = b; }
});
return found;
"""


def click_skip_seat(driver) -> bool:
    """'Select Seat / Skip Seat' popup irundhaa 'Skip Seat' click. Click aanaa True."""
    try:
        btn = driver.execute_script(_SKIP_SEAT_JS)
        if btn is None:
            return False
        print("  Seat popup: 'Skip Seat' click pannuren...")
        click_element(driver, btn)
        time.sleep(2)
        return True
    except Exception:
        return False


MAX_NEXT_CLICKS = 8  # Add-ons / Seat Selection-la connecting flights-kku evlo Next varaikkum
MAX_LOADER_WAIT = 360  # Next-kku apram IndiGo loader ("•••") evlo neram varaikkum wait (seconds)
NEXT_ERROR_RETRIES = 3  # IndiGo "Something went wrong" vandhaa adhe page-la Next evlo thadava thirumba
# Lightweight: layout calculate pannaadhu (getBoundingClientRect / innerText illa) -> IndiGo save
# nadakkumbodhu page-ai slow aakkaadhu
_LOADER_JS = r"""
var els = document.getElementsByClassName('skyplus-loader-overlay');
if (!els.length) els = document.getElementsByClassName('skyplus-loader');
for (var i = 0; i < els.length; i++) {
  var s = getComputedStyle(els[i]);
  if (s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0') return true;
}
return false;
"""
# Next-kku apram slow-aa irundha network requests (edhu neram edukkudhu-nu debug-la paakka)
_SLOW_REQUESTS_JS = r"""
return performance.getEntriesByType('resource').filter(function (e) {
    return e.duration > 1500 || (/goindigo/.test(e.name) && /fetch|xmlhttprequest/.test(e.initiatorType));
  }).slice(-60).map(function (e) {
    return Math.round(e.duration) + ' ms  status=' + (e.responseStatus || '?') + '  ' + e.initiatorType + '  ' + e.name;
  });
"""


def human_click(driver, element) -> None:
    """Unmaiyaana mouse maadhiri: button-kku scroll -> mouse move -> konjam pause -> click
    (mousemove / mouseover events-oda). Mudiyalana normal click_element."""
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", element)
        human_pause(0.4, 0.9)
        (ActionChains(driver).move_to_element_with_offset(element, random.randint(-6, 6), random.randint(-3, 3))
         .pause(random.uniform(0.2, 0.5)).click().perform())
        close_ad_tabs(driver)
    except StaleElementReferenceException:
        raise
    except Exception:
        click_element(driver, element)


def _log_slow_requests(driver, pnr: str, page: str, waited: float) -> None:
    """Next-kku apram evlo neram aachu + slow network requests -> downloads/debug/<PNR>_<page>_timing.txt"""
    try:
        rows = driver.execute_script(_SLOW_REQUESTS_JS) or []
        folder = os.path.join(DOWNLOAD_ROOT, "debug")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{pnr}_{page.replace(' ', '_')}_timing_{time.strftime('%H%M%S')}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{page}: Next click-la irundhu {waited:.0f}s{os.linesep}Slow requests (>1.5s):{os.linesep}"
                    + os.linesep.join(rows))
        print(f"  {page}: Next-kku apram {waited:.0f}s aachu. Slow requests: {len(rows)} -> {path}")
    except Exception:
        pass


def page_loading(driver) -> bool:
    """IndiGo page-la loading overlay ("•••") theriyudhaa."""
    return bool(driver.execute_script(_LOADER_JS))


def click_bottom_next(driver, pnr: str, page: str = "Add-ons", wait: int = 30, on_wait=None) -> tuple:
    """Check-in step page-la (Add-ons / Seat Selection) keezha bar-la irukkura 'Next' button
    click panni adutha step varra varaikkum wait pannum. Return: (ok, message)."""
    start, btn = time.time(), None
    while time.time() - start < wait:  # Add-ons page load aagi Next enable aagura varaikkum
        close_ad_tabs(driver)
        try:
            btn = driver.execute_script(_ADDONS_NEXT_JS)
            if btn is not None and driver.execute_script(_BUTTON_ENABLED_JS, btn):
                break
        except Exception:
            pass
        btn = None
        time.sleep(1)
    if btn is None:
        dump_page_for_debug(driver, f"{pnr}_{page.replace(' ', '_')}")
        return False, f"Next button was not found on the {page} page"

    time.sleep(2)  # page full-ah settle aaga
    step_before = driver.execute_script(_STEP_JS) or ""
    url_before = driver.current_url

    def moved() -> bool:
        """Adutha step-ku poyaachaa. Step text irundhaa adhu maarinaa dhaan (connecting flight-la
        Next adutha flight tab-ku mattum pogum, step maaraadhu); step illaadha page-na URL maarinaa."""
        step = driver.execute_script(_STEP_JS) or ""
        if step_before:
            return bool(step) and step != step_before
        return driver.current_url != url_before

    # Connecting flight (AMD-HYD, HYD-VGA): Next ovvoru flight tab-kkum -> step maarura varaikkum
    # thirumba thirumba Next (popup vandhaa Skip Seat). Adhigabatcham MAX_NEXT_CLICKS.
    max_clicks = MAX_NEXT_CLICKS if page in ("Add-ons", "Seat Selection") else 1
    # Passenger Details Next-kku apram IndiGo ellaa passengers-aiyum save panna neram edukkum
    # (loading "•••") -> adutha page varra varaikkum porumaiyaa wait; naduvula edhuvum maathaadhu.
    change_wait = 90 if page == "Passenger Details" else 15
    # IndiGo "•••" loader (save nadakkudhu) theriyura varaikkum wait-ai neettum, MAX_LOADER_WAIT varaikkum.
    # Loader odumbodhe nirutthi retry pannaa, IndiGo save mudiyaama muzhu flow thirumba aarambikkum.
    clicks, skipped_seat, done, site_errors = 0, 0, False, 0
    while clicks < max_clicks and not done:
        if clicks:
            nxt = None
            for _ in range(10):  # adutha flight tab-la Next enable aagura varaikkum
                try:
                    if moved():  # late-aa step maariduchu -> innoru click venaam
                        done = True
                        break
                    nxt = driver.execute_script(_ADDONS_NEXT_JS)
                    if nxt is not None and driver.execute_script(_BUTTON_ENABLED_JS, nxt):
                        break
                except Exception:
                    pass
                nxt = None
                time.sleep(1)
            if done or nxt is None:
                break
            print(f"  {page}: innum {step_before}-la irukku (adutha flight) -> thirumba 'Next'...")
        else:
            print(f"  {page} page ({step_before}): keezha 'Next' click pannuren...")
        try:
            driver.execute_script("if (document.activeElement) document.activeElement.blur();")  # typing focus release
            human_click(driver, driver.execute_script(_ADDONS_NEXT_JS) or btn)
        except StaleElementReferenceException:
            click_element(driver, driver.execute_script(_ADDONS_NEXT_JS))
        clicks += 1

        clicked_at = time.time()
        deadline, last_note = clicked_at + change_wait, 0
        polls = 0
        while time.time() < deadline:  # adutha step varra varaikkum
            time.sleep(2 if page == "Passenger Details" else 1)
            polls += 1
            try:
                if page_loading(driver):  # IndiGo innum save pannudhu -> porumaiyaa wait
                    deadline = max(deadline, min(time.time() + 10, clicked_at + MAX_LOADER_WAIT))
                    waited = int(time.time() - clicked_at)
                    if waited - last_note >= 30:
                        last_note = waited
                        print(f"  {page}: IndiGo innum load / save pannudhu ({waited}s)... wait pannuren")
                        if on_wait:
                            on_wait(waited)
                    continue
            except Exception:
                pass
            # IndiGo "Something went wrong, please try again" -> adhe page-la toast close panni Next mattum
            # thirumba (muzhu flow-ai restart pannaama, manual-la pannra maadhiri)
            try:
                if error_shown(driver) and not moved():
                    site_errors += 1
                    print(f"  {page}: IndiGo 'Something went wrong' ({site_errors}) -- "
                          f"{int(time.time() - clicked_at)}s-kku apram")
                    if page == "Passenger Details":
                        _log_slow_requests(driver, pnr, page, time.time() - clicked_at)
                    if site_errors > NEXT_ERROR_RETRIES:
                        break
                    close_error_toast(driver)
                    time.sleep(random.uniform(4, 7))
                    if on_wait:
                        on_wait(int(time.time() - clicked_at), retry=site_errors)
                    print(f"  {page}: Next-ai thirumba click pannuren (try again {site_errors}/{NEXT_ERROR_RETRIES})...")
                    driver.execute_script("if (document.activeElement) document.activeElement.blur();")
                    human_click(driver, driver.execute_script(_ADDONS_NEXT_JS) or btn)
                    clicked_at = time.time()
                    deadline, last_note = clicked_at + change_wait, 0
                    continue
            except StaleElementReferenceException:
                continue
            except Exception:
                pass
            if polls % 5 == 0:
                close_ad_tabs(driver)
            if page == "Seat Selection" and click_skip_seat(driver):  # Seat popup -> Skip Seat (ovvoru flight-kkum)
                skipped_seat += 1
                continue
            try:
                if moved():
                    time.sleep(2)
                    done = True
                    break
            except Exception:
                pass
        if page == "Passenger Details":
            _log_slow_requests(driver, pnr, page, time.time() - clicked_at)

    step_after = driver.execute_script(_STEP_JS) or ""
    try:
        heading = driver.execute_script(_NEXT_PAGE_SUMMARY_JS) or ""
    except Exception:
        heading = ""
    dump_page_for_debug(driver, f"{pnr}_{page.replace(' ', '_')}_next")
    if not done:
        if site_errors:
            return False, (f"IndiGo showed 'Something went wrong, please try again' after Next on the {page} page "
                           f"({site_errors} time(s), Next retried {min(site_errors, NEXT_ERROR_RETRIES)} time(s))")
        return False, f"Next was clicked {clicks} time(s) on the {page} page but the page did not change"
    message = (f"{page} Next clicked" + (f" {clicks} times (one per flight)" if clicks > 1 else "")
               + (" (Skip Seat clicked)" if skipped_seat else ""))
    if step_after or heading:
        message += f". Now on: {' · '.join(x for x in (step_after, heading[:80]) if x)}"
    print("  " + message)
    return True, message


def clean_phone(phone: str) -> str:
    """'+91 98765 43210' / '098765-43210' -> '9876543210' (India +91 page-la already irukku)."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


# Passenger Details: Nationality dropdown (readonly input -> click panna country list popover)
NATIONALITY_CSS = "input[name*='nationality' i], input[placeholder^='Nationality' i]"
_COUNTRY_SEARCH_JS = r"""
var out = null, src = arguments[0];
document.querySelectorAll('.popover__content input, [class*=popover] input, [role=listbox] input, [class*=dropdown] input').forEach(function (e) {
  var r = e.getBoundingClientRect();
  if (r.width && r.height && !e.readOnly && e !== src && !/nationality/i.test(e.name || '')
      && !/mobile|email|phone/i.test(e.name || '')) out = e;
});
return out;
"""
# Country list-la wanted country option: exact per mudhal, illana "India (IN)" maadhiri per-la start aagradhu
_COUNTRY_OPTION_JS = r"""
var want = (arguments[0] || '').toLowerCase(), alt = (arguments[1] || '').toLowerCase(), exact = null, loose = null;
document.querySelectorAll('.popover__content *, [role=listbox] *, [role=option], li, [class*=dropdown] *').forEach(function (e) {
  var t = (e.innerText || '').replace(/\s+/g, ' ').trim().toLowerCase(), r = e.getBoundingClientRect();
  if (!t || !r.width || !r.height || e.tagName === 'INPUT') return;
  if (t === want || (alt && t === alt)) exact = e;  // kadaisi = ulla irukkura element
  else if (t.indexOf(want + ' (') === 0 || t.indexOf(want + ' -') === 0) loose = e;
});
return exact || loose;
"""
DEFAULT_NATIONALITY = "India"
# Excel-la demonym / short form pottaa IndiGo list-la irukkura country per
_COUNTRY_ALIASES = {"indian": "India", "in": "India", "ind": "India", "bharat": "India",
                    "usa": "United States", "us": "United States", "america": "United States",
                    "american": "United States", "uk": "United Kingdom", "british": "United Kingdom",
                    "uae": "United Arab Emirates", "emirati": "United Arab Emirates",
                    "congolese": "Congo", "dominican": "Dominican Republic",
                    "srilankan": "Sri Lanka", "nepali": "Nepal", "nepalese": "Nepal",
                    "bangladeshi": "Bangladesh", "pakistani": "Pakistan", "canadian": "Canada",
                    "australian": "Australia", "singaporean": "Singapore", "malaysian": "Malaysia",
                    "german": "Germany", "french": "France", "chinese": "China", "japanese": "Japan"}


# Nationality per (Indian, Nepali, ...) -> country per (ellaa naadugalum)
_DEMONYMS = {'indian': 'India', 'afghan': 'Afghanistan', 'albanian': 'Albania', 'algerian': 'Algeria', 'andorran': 'Andorra', 'angolan': 'Angola', 'antiguan': 'Antigua and Barbuda', 'argentine': 'Argentina', 'armenian': 'Armenia', 'australian': 'Australia', 'austrian': 'Austria', 'azerbaijani': 'Azerbaijan', 'bahamian': 'Bahamas', 'bahraini': 'Bahrain', 'bangladeshi': 'Bangladesh', 'barbadian': 'Barbados', 'belarusian': 'Belarus', 'belgian': 'Belgium', 'belizean': 'Belize', 'beninese': 'Benin', 'bhutanese': 'Bhutan', 'bolivian': 'Bolivia', 'bosnian': 'Bosnia and Herzegovina', 'motswana': 'Botswana', 'brazilian': 'Brazil', 'bruneian': 'Brunei', 'bulgarian': 'Bulgaria', 'burkinabe': 'Burkina Faso', 'burundian': 'Burundi', 'cambodian': 'Cambodia', 'cameroonian': 'Cameroon', 'canadian': 'Canada', 'capeverdean': 'Cape Verde', 'centralafrican': 'Central African Republic', 'chadian': 'Chad', 'chilean': 'Chile', 'chinese': 'China', 'colombian': 'Colombia', 'comorian': 'Comoros', 'costarican': 'Costa Rica', 'croatian': 'Croatia', 'cuban': 'Cuba', 'cypriot': 'Cyprus', 'czech': 'Czech Republic', 'danish': 'Denmark', 'djiboutian': 'Djibouti', 'timorese': 'East Timor', 'ecuadorian': 'Ecuador', 'egyptian': 'Egypt', 'salvadoran': 'El Salvador', 'equatorialguinean': 'Equatorial Guinea', 'eritrean': 'Eritrea', 'estonian': 'Estonia', 'swazi': 'Eswatini', 'ethiopian': 'Ethiopia', 'fijian': 'Fiji', 'finnish': 'Finland', 'french': 'France', 'gabonese': 'Gabon', 'gambian': 'Gambia', 'georgian': 'Georgia', 'german': 'Germany', 'ghanaian': 'Ghana', 'greek': 'Greece', 'grenadian': 'Grenada', 'guatemalan': 'Guatemala', 'guinean': 'Guinea', 'bissauguinean': 'Guinea-Bissau', 'guyanese': 'Guyana', 'haitian': 'Haiti', 'honduran': 'Honduras', 'hongkonger': 'Hong Kong', 'hungarian': 'Hungary', 'icelandic': 'Iceland', 'indonesian': 'Indonesia', 'iranian': 'Iran', 'iraqi': 'Iraq', 'irish': 'Ireland', 'israeli': 'Israel', 'italian': 'Italy', 'ivorian': 'Ivory Coast', 'jamaican': 'Jamaica', 'japanese': 'Japan', 'jordanian': 'Jordan', 'kazakh': 'Kazakhstan', 'kenyan': 'Kenya', 'ikiribati': 'Kiribati', 'kosovar': 'Kosovo', 'kuwaiti': 'Kuwait', 'kyrgyz': 'Kyrgyzstan', 'lao': 'Laos', 'latvian': 'Latvia', 'lebanese': 'Lebanon', 'basotho': 'Lesotho', 'liberian': 'Liberia', 'libyan': 'Libya', 'liechtensteiner': 'Liechtenstein', 'lithuanian': 'Lithuania', 'luxembourgish': 'Luxembourg', 'macanese': 'Macau', 'malagasy': 'Madagascar', 'malawian': 'Malawi', 'malaysian': 'Malaysia', 'maldivian': 'Maldives', 'malian': 'Mali', 'maltese': 'Malta', 'marshallese': 'Marshall Islands', 'mauritanian': 'Mauritania', 'mauritian': 'Mauritius', 'mexican': 'Mexico', 'micronesian': 'Micronesia', 'moldovan': 'Moldova', 'monegasque': 'Monaco', 'mongolian': 'Mongolia', 'montenegrin': 'Montenegro', 'moroccan': 'Morocco', 'mozambican': 'Mozambique', 'burmese': 'Myanmar', 'namibian': 'Namibia', 'nauruan': 'Nauru', 'nepali': 'Nepal', 'dutch': 'Netherlands', 'newzealander': 'New Zealand', 'nicaraguan': 'Nicaragua', 'nigerien': 'Niger', 'nigerian': 'Nigeria', 'northkorean': 'North Korea', 'macedonian': 'North Macedonia', 'norwegian': 'Norway', 'omani': 'Oman', 'pakistani': 'Pakistan', 'palauan': 'Palau', 'palestinian': 'Palestine', 'panamanian': 'Panama', 'papuanewguinean': 'Papua New Guinea', 'paraguayan': 'Paraguay', 'peruvian': 'Peru', 'filipino': 'Philippines', 'polish': 'Poland', 'portuguese': 'Portugal', 'qatari': 'Qatar', 'romanian': 'Romania', 'russian': 'Russia', 'rwandan': 'Rwanda', 'kittitian': 'Saint Kitts and Nevis', 'saintlucian': 'Saint Lucia', 'vincentian': 'Saint Vincent and the Grenadines', 'samoan': 'Samoa', 'sammarinese': 'San Marino', 'saotomean': 'Sao Tome and Principe', 'saudi': 'Saudi Arabia', 'senegalese': 'Senegal', 'serbian': 'Serbia', 'seychellois': 'Seychelles', 'sierraleonean': 'Sierra Leone', 'singaporean': 'Singapore', 'slovak': 'Slovakia', 'slovenian': 'Slovenia', 'solomonislander': 'Solomon Islands', 'somali': 'Somalia', 'southafrican': 'South Africa', 'southkorean': 'South Korea', 'southsudanese': 'South Sudan', 'spanish': 'Spain', 'srilankan': 'Sri Lanka', 'sudanese': 'Sudan', 'surinamese': 'Suriname', 'swedish': 'Sweden', 'swiss': 'Switzerland', 'syrian': 'Syria', 'taiwanese': 'Taiwan', 'tajik': 'Tajikistan', 'tanzanian': 'Tanzania', 'thai': 'Thailand', 'togolese': 'Togo', 'tongan': 'Tonga', 'trinidadian': 'Trinidad and Tobago', 'tunisian': 'Tunisia', 'turkish': 'Turkey', 'turkmen': 'Turkmenistan', 'tuvaluan': 'Tuvalu', 'ugandan': 'Uganda', 'ukrainian': 'Ukraine', 'emirati': 'United Arab Emirates', 'british': 'United Kingdom', 'american': 'United States', 'uruguayan': 'Uruguay', 'uzbek': 'Uzbekistan', 'nivanuatu': 'Vanuatu', 'vatican': 'Vatican City', 'venezuelan': 'Venezuela', 'vietnamese': 'Vietnam', 'yemeni': 'Yemen', 'zambian': 'Zambia', 'zimbabwean': 'Zimbabwe'}
_COUNTRY_KEYS = {'india': 'India', 'afghanistan': 'Afghanistan', 'albania': 'Albania', 'algeria': 'Algeria', 'andorra': 'Andorra', 'angola': 'Angola', 'antiguaandbarbuda': 'Antigua and Barbuda', 'argentina': 'Argentina', 'armenia': 'Armenia', 'australia': 'Australia', 'austria': 'Austria', 'azerbaijan': 'Azerbaijan', 'bahamas': 'Bahamas', 'bahrain': 'Bahrain', 'bangladesh': 'Bangladesh', 'barbados': 'Barbados', 'belarus': 'Belarus', 'belgium': 'Belgium', 'belize': 'Belize', 'benin': 'Benin', 'bhutan': 'Bhutan', 'bolivia': 'Bolivia', 'bosniaandherzegovina': 'Bosnia and Herzegovina', 'botswana': 'Botswana', 'brazil': 'Brazil', 'brunei': 'Brunei', 'bulgaria': 'Bulgaria', 'burkinafaso': 'Burkina Faso', 'burundi': 'Burundi', 'cambodia': 'Cambodia', 'cameroon': 'Cameroon', 'canada': 'Canada', 'capeverde': 'Cape Verde', 'centralafricanrepublic': 'Central African Republic', 'chad': 'Chad', 'chile': 'Chile', 'china': 'China', 'colombia': 'Colombia', 'comoros': 'Comoros', 'congo': 'Congo', 'costarica': 'Costa Rica', 'croatia': 'Croatia', 'cuba': 'Cuba', 'cyprus': 'Cyprus', 'czechrepublic': 'Czech Republic', 'democraticrepublicofthecongo': 'Democratic Republic of the Congo', 'denmark': 'Denmark', 'djibouti': 'Djibouti', 'dominica': 'Dominica', 'dominicanrepublic': 'Dominican Republic', 'easttimor': 'East Timor', 'ecuador': 'Ecuador', 'egypt': 'Egypt', 'elsalvador': 'El Salvador', 'equatorialguinea': 'Equatorial Guinea', 'eritrea': 'Eritrea', 'estonia': 'Estonia', 'eswatini': 'Eswatini', 'ethiopia': 'Ethiopia', 'fiji': 'Fiji', 'finland': 'Finland', 'france': 'France', 'gabon': 'Gabon', 'gambia': 'Gambia', 'georgia': 'Georgia', 'germany': 'Germany', 'ghana': 'Ghana', 'greece': 'Greece', 'grenada': 'Grenada', 'guatemala': 'Guatemala', 'guinea': 'Guinea', 'guineabissau': 'Guinea-Bissau', 'guyana': 'Guyana', 'haiti': 'Haiti', 'honduras': 'Honduras', 'hongkong': 'Hong Kong', 'hungary': 'Hungary', 'iceland': 'Iceland', 'indonesia': 'Indonesia', 'iran': 'Iran', 'iraq': 'Iraq', 'ireland': 'Ireland', 'israel': 'Israel', 'italy': 'Italy', 'ivorycoast': 'Ivory Coast', 'jamaica': 'Jamaica', 'japan': 'Japan', 'jordan': 'Jordan', 'kazakhstan': 'Kazakhstan', 'kenya': 'Kenya', 'kiribati': 'Kiribati', 'kosovo': 'Kosovo', 'kuwait': 'Kuwait', 'kyrgyzstan': 'Kyrgyzstan', 'laos': 'Laos', 'latvia': 'Latvia', 'lebanon': 'Lebanon', 'lesotho': 'Lesotho', 'liberia': 'Liberia', 'libya': 'Libya', 'liechtenstein': 'Liechtenstein', 'lithuania': 'Lithuania', 'luxembourg': 'Luxembourg', 'macau': 'Macau', 'madagascar': 'Madagascar', 'malawi': 'Malawi', 'malaysia': 'Malaysia', 'maldives': 'Maldives', 'mali': 'Mali', 'malta': 'Malta', 'marshallislands': 'Marshall Islands', 'mauritania': 'Mauritania', 'mauritius': 'Mauritius', 'mexico': 'Mexico', 'micronesia': 'Micronesia', 'moldova': 'Moldova', 'monaco': 'Monaco', 'mongolia': 'Mongolia', 'montenegro': 'Montenegro', 'morocco': 'Morocco', 'mozambique': 'Mozambique', 'myanmar': 'Myanmar', 'namibia': 'Namibia', 'nauru': 'Nauru', 'nepal': 'Nepal', 'netherlands': 'Netherlands', 'newzealand': 'New Zealand', 'nicaragua': 'Nicaragua', 'niger': 'Niger', 'nigeria': 'Nigeria', 'northkorea': 'North Korea', 'northmacedonia': 'North Macedonia', 'norway': 'Norway', 'oman': 'Oman', 'pakistan': 'Pakistan', 'palau': 'Palau', 'palestine': 'Palestine', 'panama': 'Panama', 'papuanewguinea': 'Papua New Guinea', 'paraguay': 'Paraguay', 'peru': 'Peru', 'philippines': 'Philippines', 'poland': 'Poland', 'portugal': 'Portugal', 'qatar': 'Qatar', 'romania': 'Romania', 'russia': 'Russia', 'rwanda': 'Rwanda', 'saintkittsandnevis': 'Saint Kitts and Nevis', 'saintlucia': 'Saint Lucia', 'saintvincentandthegrenadines': 'Saint Vincent and the Grenadines', 'samoa': 'Samoa', 'sanmarino': 'San Marino', 'saotomeandprincipe': 'Sao Tome and Principe', 'saudiarabia': 'Saudi Arabia', 'senegal': 'Senegal', 'serbia': 'Serbia', 'seychelles': 'Seychelles', 'sierraleone': 'Sierra Leone', 'singapore': 'Singapore', 'slovakia': 'Slovakia', 'slovenia': 'Slovenia', 'solomonislands': 'Solomon Islands', 'somalia': 'Somalia', 'southafrica': 'South Africa', 'southkorea': 'South Korea', 'southsudan': 'South Sudan', 'spain': 'Spain', 'srilanka': 'Sri Lanka', 'sudan': 'Sudan', 'suriname': 'Suriname', 'sweden': 'Sweden', 'switzerland': 'Switzerland', 'syria': 'Syria', 'taiwan': 'Taiwan', 'tajikistan': 'Tajikistan', 'tanzania': 'Tanzania', 'thailand': 'Thailand', 'togo': 'Togo', 'tonga': 'Tonga', 'trinidadandtobago': 'Trinidad and Tobago', 'tunisia': 'Tunisia', 'turkey': 'Turkey', 'turkmenistan': 'Turkmenistan', 'tuvalu': 'Tuvalu', 'uganda': 'Uganda', 'ukraine': 'Ukraine', 'unitedarabemirates': 'United Arab Emirates', 'unitedkingdom': 'United Kingdom', 'unitedstates': 'United States', 'uruguay': 'Uruguay', 'uzbekistan': 'Uzbekistan', 'vanuatu': 'Vanuatu', 'vaticancity': 'Vatican City', 'venezuela': 'Venezuela', 'vietnam': 'Vietnam', 'yemen': 'Yemen', 'zambia': 'Zambia', 'zimbabwe': 'Zimbabwe'}


def country_name(value: str) -> str:
    """Excel / Single Upload nationality -> country per (kaali-na India). 'indian' -> 'India'."""
    text = " ".join(str(value or "").split())
    if not text:
        return DEFAULT_NATIONALITY
    key = re.sub(r"[^a-z]", "", text.lower())
    return _COUNTRY_ALIASES.get(key) or _COUNTRY_KEYS.get(key) or _DEMONYMS.get(key) or text.title()


def _nat_same(current: str, wanted: str) -> bool:
    cur, want = (current or "").strip().lower(), wanted.lower()
    return cur == want or cur.startswith(want + " (") or (want == "india" and cur == "indian")


def set_nationality_india(driver, root=None, country: str = "", force: bool = False) -> int:
    """Nationality dropdown-la country select pannum (kaali-na 'India'). root kuduthaa andha
    passenger box-kkulla mattum. Kaali field mattum fill; force=True (Excel / Single Upload-la
    nationality kuduthirundhaa) vera country irundhaalum maathum. Evlo field set aachu-nu return."""
    want = country_name(country)
    alt = "indian" if want == "India" else ""
    done = 0
    for el in (root or driver).find_elements(By.CSS_SELECTOR, NATIONALITY_CSS):
        try:
            current = (el.get_attribute("value") or "").strip()
            if not el.is_displayed() or (current and (not force or _nat_same(current, want))):
                continue
            driver.execute_script("arguments[0].scrollIntoView({block:'center', behavior:'instant'});", el)
            time.sleep(0.5)
            click_element(driver, el)  # country list open
            time.sleep(1.2)
            search = driver.execute_script(_COUNTRY_SEARCH_JS, el)
            if search is not None:  # list-la search box irundhaa country per type
                search.send_keys(Keys.CONTROL, "a", Keys.DELETE)
                human_type(search, want, 0.05, 0.12)
                time.sleep(1.2)
            option = driver.execute_script(_COUNTRY_OPTION_JS, want, alt)
            if option is None:
                print(f"  Nationality list-la '{want}' kidaikkala.")
                el.send_keys(Keys.ESCAPE)
                continue
            click_element(driver, option)
            time.sleep(1)
            value = (el.get_attribute("value") or "").strip()
            print(f"  Nationality: {value or want}")
            done += 1
        except Exception as e:
            if isinstance(e, StaleElementReferenceException):
                raise  # caller pudhu element-oda thirumba try pannum
            print(f"  Nationality set aagala: {_short_error(e)}")
    return done


# Passenger Details: ovvoru passenger-um oru accordion (1st mattum open; matha passengers-oda
# fields collapse-la DOM-la kooda irukkaadhu). Header click panna open aagum.
PAX_HEADER_CSS = "form[class*='details-form'] .skyplus-accordion__header"
COPY_FOR_ALL_ID = "copy-for-all-checkbox"  # "Copy Mobile Number and Email for all passengers"


def _type_into(driver, el, value: str) -> None:
    driver.execute_script("arguments[0].scrollIntoView({block:'center', behavior:'instant'});", el)
    time.sleep(0.4)
    try:
        el.click()
    except Exception:  # vera element mela irundhaa (eg: fixed bar) -> focus mattum
        driver.execute_script("arguments[0].focus();", el)
    el.send_keys(Keys.CONTROL, "a", Keys.DELETE)
    human_type(el, value, 0.05, 0.15)  # React form-ku unmaiyaana typing
    el.send_keys(Keys.TAB)  # blur -> IndiGo form validation run aagum


def _nat_wrong(root, nationality: str) -> bool:
    """Nationality field kaali, illa (Excel-la kuduthirundhaa) vera country -> True."""
    if _empty_fields(root, NATIONALITY_CSS):
        return True
    if not (nationality or "").strip():
        return False
    want = country_name(nationality)
    return any(not _nat_same(e.get_attribute("value"), want)
               for e in root.find_elements(By.CSS_SELECTOR, NATIONALITY_CSS) if e.is_displayed())


def _fill_one_passenger(driver, get_root, phone: str, email: str, nationality: str = "") -> tuple:
    """Oru passenger box: Nationality (Excel-la irukkuradhu; kaali-na India), Mobile, Email fill, apram check.
    get_root() -> andha passenger box-ai ovvoru thadavaiyum pudhusaa thedum (value select / type
    pannadhum page re-render aagi pazhaya element stale aagalaam).
    Return: (typed_count, nationality_count, missing_fields)."""
    def retry(fn):
        for i in range(3):
            try:
                return fn()
            except StaleElementReferenceException:
                time.sleep(0.8)
        return fn()

    nat = 0
    force = bool((nationality or "").strip())
    for _ in range(2):  # dropdown select-kku apram re-render -> thirumba paarththu innum kaali-na try
        nat += retry(lambda: set_nationality_india(driver, get_root(), nationality, force))
        if not retry(lambda: _nat_wrong(get_root(), nationality)):
            break
    typed = 0
    for name, value in (("mobile", phone), ("email", email)):
        if not value:
            continue
        for _ in range(2):
            els = retry(lambda: [e for e in get_root().find_elements(By.CSS_SELECTOR, f"input[name='{name}']")
                                 if e.is_displayed() and not _same_value(name, e.get_attribute("value"), value)])
            if not els:
                break
            try:
                _type_into(driver, els[0], value)
                typed += 1
            except StaleElementReferenceException:
                time.sleep(0.8)
    time.sleep(0.5)

    def check():
        root, missing = get_root(), []
        if _nat_wrong(root, nationality):
            missing.append(f"Nationality ({country_name(nationality)})")
        for label, name, value in (("Mobile", "mobile", phone), ("Email", "email", email)):
            els = [e for e in root.find_elements(By.CSS_SELECTOR, f"input[name='{name}']") if e.is_displayed()]
            if value and (not els or any(not _same_value(name, e.get_attribute("value"), value) for e in els)):
                missing.append(label)  # field-ae kidaikkala / vera value -> fill aagala-nu dhaan
        return missing
    return typed, nat, retry(check)


def _same_value(name: str, current, wanted: str) -> bool:
    """Field-la irukkura value, namma fill panna vendiya value-aa (mobile: digits mattum compare)."""
    current = (current or "").strip()
    if name == "mobile":
        return clean_phone(current) == clean_phone(wanted)
    return current.lower() == (wanted or "").strip().lower()


_TITLES = {"MR", "MRS", "MS", "MSTR", "MISS", "DR", "MASTER", "PROF"}


def _name_tokens(name: str) -> list:
    return [w for w in re.findall(r"[A-Z]+", (name or "").upper()) if w not in _TITLES]


def match_contact(pax_name: str, contacts: list, used: set):
    """Passenger per (eg: 'MR Challa Shyam')-la Excel Last Name (eg: 'Shyam' / 'Challa') irukkura
    contact index. Innum use aagaadha row munnaadi; perla kadaisi word match aanaa adhukku mudhal
    preference. Match illana None."""
    pax = _name_tokens(pax_name)
    best = None
    for i, (last, *_) in enumerate(contacts):
        words = _name_tokens(last)
        if not words or not all(w in pax for w in words):
            continue
        score = (i not in used, pax[-1:] == words[-1:], len(words))
        if best is None or score > best[0]:
            best = (score, i)
    return None if best is None else best[1]


def _empty_fields(root, css: str) -> list:
    return [e for e in root.find_elements(By.CSS_SELECTOR, css)
            if e.is_displayed() and not (e.get_attribute("value") or "").strip()]


def _tick_copy_for_all(driver, root) -> bool:
    """1st passenger keezha 'Copy Mobile Number and Email for all passengers' tick."""
    try:
        box = root.find_elements(By.ID, COPY_FOR_ALL_ID) or driver.find_elements(By.ID, COPY_FOR_ALL_ID)
        if not box or box[0].is_selected():
            return False
        labels = driver.find_elements(By.CSS_SELECTOR, f"label[for='{COPY_FOR_ALL_ID}']")
        click_element(driver, labels[0] if labels else box[0])
        time.sleep(1)
        print("  'Copy Mobile Number and Email for all passengers' tick pannen.")
        return True
    except Exception:
        return False


def fill_passenger_contact(driver, pnr: str, phone: str, email: str, wait: int = 20,
                           contacts: list | None = None, copy_all: bool = False,
                           nationality: str = "") -> tuple:
    """Passenger Details page (Step 3/4): ELLA passengers-oda Nationality (India), Mobile No.,
    Email fill pannum. Ovvoru passenger accordion-aiyum open panni fill panni check pannum.
    Yaaraavadhu fill aagalana (ok=False) -> caller Next kudukka koodaadhu.
    contacts = [(last_name, phone, email), ...] (same PNR Excel rows): passenger per-la Last Name
    match aana row-oda Phone / Email andha passenger-kku; match illana phone / email (1st row).
    copy_all=True (Excel-la same PNR rows): 1st passenger-ai mattum fill panni "Copy Mobile Number
    and Email for all passengers" box tick; matha passengers-ai thani-aa fill pannaadhu.
    Sariyaana value already irundhaa thodaadhu. Next click pannaadhu. Return: (ok, message).
    nationality = 1st row-oda Nationality; contacts-la 4th value = andha row-oda Nationality
    (Last Name match aana passenger-kku). Kaali-na India."""
    contacts = [(c[0], clean_phone(c[1]), (c[2] or "").strip(), (c[3] if len(c) > 3 else "") or "")
                for c in (contacts or [])]
    # Ellaa rows-um ore Phone / Email-na "Copy for all" podhum; vera vera-na ovvoru passenger-kkum tani
    per_pax = not copy_all and any((p and p != clean_phone(phone)) or (e and e.lower() != (email or "").strip().lower())
                                   for _, p, e, _ in contacts)
    used: set = set()
    matched = 0

    def details_for(pax_name: str) -> tuple:
        """(phone, email, matched Excel last name, nationality). copy_all-la Phone / Email 1st row-dhu
        dhaan (Copy for all), Nationality mattum per match aana row-dhu."""
        nonlocal matched
        i = match_contact(pax_name, contacts, used) if contacts and pax_name else None
        if i is None:
            return phone, email, "", nationality
        used.add(i)
        matched += 1
        last, p, e, n = contacts[i]
        if copy_all:
            return phone, email, last, n or nationality
        return p or phone, e or email, last, n or nationality
    phone, email = clean_phone(phone), (email or "").strip()
    if not (phone or email):
        return True, ""
    start, fields = time.time(), []
    while time.time() - start < wait:  # form load aagura varaikkum
        close_ad_tabs(driver)
        fields = [e for e in driver.find_elements(By.CSS_SELECTOR, "input[name='mobile'], input[name='email']")
                  if e.is_displayed() and e.is_enabled()]
        if fields:
            break
        time.sleep(1)
    if not fields:
        dump_page_for_debug(driver, f"{pnr}_contact")
        return False, "Mobile / Email fields were not found on the Passenger Details page"

    # "Add customer details" box varaikkum scroll (keezha fixed Next bar maraikkaadha idathula)
    driver.execute_script("arguments[0].scrollIntoView({block:'center', behavior:'instant'});", fields[0])
    time.sleep(1.5)

    headers = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)
    total = len(headers)
    typed = nat_count = 0
    nat_used: set = set()   # message-la kaatta: set aana countries
    problems = []
    if not headers:  # accordion illaadha page (oru passenger) -> page muzhusum
        p_phone, p_email, _, p_nat = details_for("")
        t, n, missing = _fill_one_passenger(driver, lambda: driver, p_phone, p_email, p_nat)
        typed, nat_count = t, n
        nat_used.add(country_name(p_nat))
        if missing:
            problems.append(f"passenger 1: {', '.join(missing)}")
        total = 1
    def pax_root(i):
        def get():
            h = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[i]
            return h.find_element(By.XPATH, "./ancestor::div[contains(concat(' ', normalize-space(@class), ' '),"
                                            " ' skyplus-accordion ')][1]")
        return get

    # Pala passengers + "Copy Mobile Number and Email for all passengers" box irundhaa: 1st passenger
    # mattum fill + box tick. Matha passengers-oda details-ai thodaadhu (background-la maathaadhu).
    if headers and (copy_all or len(headers) > 1) and driver.find_elements(By.ID, COPY_FOR_ALL_ID):
        return _fill_first_and_copy_all(driver, pnr, pax_root(0), phone, email, total,
                                        nat_for=lambda pax_name: details_for(pax_name)[3])

    for idx in range(len(headers)):
        try:
            header = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[idx]
            name = (header.text or "").splitlines()[0].strip() if header.text else f"passenger {idx + 1}"
            if header.get_attribute("aria-expanded") != "true":  # collapse-la -> open
                click_element(driver, header)
                for _ in range(10):
                    time.sleep(0.5)
                    if driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[idx].get_attribute("aria-expanded") == "true":
                        break
                time.sleep(1)
            p_phone, p_email, by, p_nat = details_for(name)  # per match aana Excel row-oda details
            t, n, missing = _fill_one_passenger(driver, pax_root(idx), p_phone, p_email, p_nat)
            typed += t
            nat_count += n
            nat_used.add(country_name(p_nat))
            if idx == 0 and not per_pax and _tick_copy_for_all(driver, pax_root(0)()):
                time.sleep(1)
            if missing:
                problems.append(f"{name}: {', '.join(missing)}")
            src = f"Excel row '{by}'" if by else "1st row details"
            print(f"  Passenger {idx + 1}/{total} ({name}) <- {src} [{p_phone} / {p_email} / {country_name(p_nat)}]: "
                  + ("OK" if not missing else "NOT filled: " + ", ".join(missing)))
        except Exception as e:
            problems.append(f"passenger {idx + 1}: {_short_error(e)}")
            print(f"  Passenger {idx + 1}/{total}: fill aagala ({_short_error(e)})")

    dump_page_for_debug(driver, f"{pnr}_contact")
    if problems:
        msg = (f"Not all passengers' details could be filled ({len(problems)} of {total}), Next was NOT clicked: "
               + "; ".join(problems[:5]) + (" …" if len(problems) > 5 else ""))
        print("  " + msg)
        return False, msg
    msg = f"Nationality, Mobile and Email filled for all {total} passenger{'s' * (total != 1)} on Passenger Details"
    if nat_count:
        msg += f" (Nationality set to {', '.join(sorted(nat_used))} for {nat_count})"
    if contacts and len(contacts) > 1 and not copy_all:
        msg += f"; {matched} matched to their Excel row by Last Name, {total - matched} used the first row's details"
    print("  " + msg)
    return True, msg


def _pax_root_getter(driver, i: int):
    """i-aavadhu passenger accordion box-ai ovvoru thadavaiyum pudhusaa thedum (stale aagaama)."""
    def get():
        h = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[i]
        return h.find_element(By.XPATH, "./ancestor::div[contains(concat(' ', normalize-space(@class), ' '),"
                                        " ' skyplus-accordion ')][1]")
    return get


def _open_pax(driver, i: int) -> str:
    """i-aavadhu passenger box collapse-la irundhaa open. Passenger per return."""
    header = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[i]
    name = (header.text or "").splitlines()[0].strip() if header.text else f"passenger {i + 1}"
    if header.get_attribute("aria-expanded") != "true":
        click_element(driver, header)
        for _ in range(10):
            time.sleep(0.5)
            if driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[i].get_attribute("aria-expanded") == "true":
                break
        time.sleep(1)
    return name


def _set_nationality_for(driver, get_root, nationality: str = "") -> bool:
    """Andha passenger box-la Nationality (Excel-la irukkuradhu; kaali-na India). Set aagirundhaa True."""
    force = bool((nationality or "").strip())
    for _ in range(3):
        try:
            set_nationality_india(driver, get_root(), nationality, force)
            if not _nat_wrong(get_root(), nationality):
                return True
        except StaleElementReferenceException:
            time.sleep(0.8)
    return not _nat_wrong(get_root(), nationality)


def _fill_first_and_copy_all(driver, pnr: str, get_root, phone: str, email: str, total: int,
                             nat_for=None) -> tuple:
    """1st passenger Nationality / Mobile / Email fill -> 'Copy Mobile Number and Email for all
    passengers' box tick -> keezha ovvoru passenger-kkum Nationality (Mobile / Email thodaadhu).
    nat_for(passenger name) -> andha passenger-oda Excel Nationality (kaali-na India).
    Return: (ok, message)."""
    nat_for = nat_for or (lambda _name: "")
    try:
        header = driver.find_elements(By.CSS_SELECTOR, PAX_HEADER_CSS)[0]
        if header.get_attribute("aria-expanded") != "true":
            click_element(driver, header)
            time.sleep(1.5)
        name = (header.text or "").splitlines()[0].strip() if header.text else "passenger 1"
        first_nat = nat_for(name)
        _, nat, missing = _fill_one_passenger(driver, get_root, phone, email, first_nat)
        nat_used = {country_name(first_nat)}
        if missing:
            dump_page_for_debug(driver, f"{pnr}_contact")
            return False, f"First passenger ({name}) could not be filled: {', '.join(missing)}. Next was NOT clicked"
        _tick_copy_for_all(driver, get_root())
        boxes = driver.find_elements(By.ID, COPY_FOR_ALL_ID)
        ticked = bool(boxes) and driver.execute_script("return arguments[0].checked;", boxes[0])
        dump_page_for_debug(driver, f"{pnr}_contact")
        if not ticked:
            return False, ("First passenger filled, but the 'Copy Mobile Number and Email for all passengers' "
                           "box could not be ticked. Next was NOT clicked")
        # Copy-kku apram keezha ovvoru passenger-kkum Nationality = India mattum (Mobile / Email thodaadhu)
        nat_missing = []
        for idx in range(1, total):
            try:
                pax_name = _open_pax(driver, idx)
                pax_nat = nat_for(pax_name)
                if not _set_nationality_for(driver, _pax_root_getter(driver, idx), pax_nat):
                    nat_missing.append(f"{pax_name} ({country_name(pax_nat)})")
                    print(f"  Passenger {idx + 1}/{total} ({pax_name}): Nationality set aagala")
                else:
                    nat_used.add(country_name(pax_nat))
                    print(f"  Passenger {idx + 1}/{total} ({pax_name}): Nationality {country_name(pax_nat)}")
            except Exception as e:
                nat_missing.append(f"passenger {idx + 1}")
                print(f"  Passenger {idx + 1}/{total}: Nationality set aagala ({_short_error(e)})")
        dump_page_for_debug(driver, f"{pnr}_contact")
        if nat_missing:
            return False, (f"First passenger filled and Copy for all ticked, but Nationality could not be set for "
                           f"{len(nat_missing)} passenger(s): " + ", ".join(nat_missing[:5])
                           + (" …" if len(nat_missing) > 5 else "") + ". Next was NOT clicked")
        msg = (f"First passenger ({name}) filled, 'Copy Mobile Number and Email for all passengers' ticked "
               f"and Nationality ({', '.join(sorted(nat_used))}) set for all {total} passengers")
        print("  " + msg)
        return True, msg
    except Exception as e:
        dump_page_for_debug(driver, f"{pnr}_contact")
        return False, f"Passenger Details could not be filled: {_short_error(e)}"


def _short_error(e: Exception) -> str:
    return ((getattr(e, "msg", None) or str(e)).strip().splitlines() or ["error"])[0][:100]


# Passenger Details page kadaisila irukkura rendu boxes:
#   gdpr-consent      -> "By clicking Next you give consent ... Privacy Policy"
#   marketing-consent -> "I would like to receive the latest offers and deals ..."
CONSENT_BOX_IDS = ("gdpr-consent", "marketing-consent")


def tick_consent_boxes(driver, pnr: str) -> tuple:
    """Page end varaikkum scroll panni, left side irukkura rendu consent boxes-ah tick pannum.
    Already tick-na thodaadhu. Return: (ok, message)."""
    # 3) Page end varaikkum scroll
    driver.execute_script("window.scrollTo({top: document.body.scrollHeight, behavior: 'instant'});")
    time.sleep(1.5)
    ticked, missing = 0, []
    for box_id in CONSENT_BOX_IDS:
        boxes = driver.find_elements(By.ID, box_id)
        if not boxes:
            missing.append(box_id)
            continue
        box = boxes[0]
        if box.is_selected():
            continue
        driver.execute_script("arguments[0].scrollIntoView({block:'center', behavior:'instant'});", box)
        time.sleep(0.5)
        # Styled checkbox: input hidden, label dhaan theriyum -> label click, illana JS click
        labels = driver.find_elements(By.CSS_SELECTOR, f"label[for='{box_id}']")
        try:
            (labels[0] if labels else box).click()
        except Exception:
            driver.execute_script("arguments[0].click();", box)
        time.sleep(0.5)
        if not box.is_selected():
            driver.execute_script("arguments[0].click();", box)
            time.sleep(0.5)
        ticked += box.is_selected()
    if "gdpr-consent" in missing:
        dump_page_for_debug(driver, f"{pnr}_consent")
        return False, "Privacy consent box was not found on the Passenger Details page"
    not_ticked = [b for b in CONSENT_BOX_IDS if b not in missing
                  and not driver.find_element(By.ID, b).is_selected()]
    if not_ticked:
        dump_page_for_debug(driver, f"{pnr}_consent")
        return False, "Could not tick: " + ", ".join(not_ticked)
    msg = "Consent boxes ticked"
    print("  " + msg)
    return True, msg


# Step 4/4 "Things not allowed on flights" (dangerous-goods.html): left side box + button
_DG_BOX_JS = r"""
// Desktop / mobile rendu copy irukku (same id) -> screen-la theriyura box container
var out = null;
document.querySelectorAll('.skyplus-checkbox-container.terms').forEach(function (c) {
    var r = c.getBoundingClientRect();
    if (!out && r.width && r.height && getComputedStyle(c).display !== 'none') { out = c; }
});
return out;
"""
_AGREE_BUTTON_JS = r"""
var found = null;
document.querySelectorAll('button').forEach(function (b) {
    var r = b.getBoundingClientRect();
    if (/agree\s+and\s+continue/i.test(b.innerText || '') && r.width && r.height) { found = b; }
});
return found;
"""


def accept_dangerous_goods(driver, pnr: str, wait: int = 30) -> tuple:
    """Dangerous goods page (Step 4/4): page scroll -> left side box tick -> 'Agree and Continue'.
    Return: (ok, message)."""
    start, box = time.time(), None
    while time.time() - start < wait:  # page load aagura varaikkum
        close_ad_tabs(driver)
        try:
            box = driver.execute_script(_DG_BOX_JS)
            if box is not None and driver.execute_script(_AGREE_BUTTON_JS) is not None:
                break
        except Exception:
            pass
        box = None
        time.sleep(1)
    if box is None:
        dump_page_for_debug(driver, f"{pnr}_dangerous_goods")
        return False, "Dangerous goods box was not found on Step 4/4"

    # 1) Page scroll -> box screen naduvula
    time.sleep(1.5)
    driver.execute_script("arguments[0].scrollIntoView({block:'center', behavior:'instant'});", box)
    time.sleep(1)

    # 2) Box tick (styled checkbox: label click, illana JS click)
    def ticked():
        b = driver.execute_script(_DG_BOX_JS)
        inp = b.find_element(By.CSS_SELECTOR, "input[type=checkbox]") if b is not None else None
        return inp is not None and inp.is_selected(), inp
    is_on, inp = ticked()
    if not is_on:
        try:
            box.find_element(By.TAG_NAME, "label").click()
        except Exception:
            driver.execute_script("arguments[0].click();", inp)
        time.sleep(1)
        is_on, inp = ticked()
        if not is_on and inp is not None:
            driver.execute_script("arguments[0].click();", inp)
            time.sleep(1)
            is_on, inp = ticked()
    if not is_on:
        dump_page_for_debug(driver, f"{pnr}_dangerous_goods")
        return False, "Could not tick the dangerous goods box"
    print("  Dangerous goods box tick aachu.")

    # 3) 'Agree and Continue' enable aagura varaikkum wait -> click
    btn = None
    for _ in range(15):
        btn = driver.execute_script(_AGREE_BUTTON_JS)
        if btn is not None and driver.execute_script(_BUTTON_ENABLED_JS, btn):
            break
        btn = None
        time.sleep(1)
    if btn is None:
        dump_page_for_debug(driver, f"{pnr}_dangerous_goods")
        return False, "Box ticked but Agree and Continue stayed disabled"
    url_before = driver.current_url
    print("  'Agree and Continue' click pannuren...")
    click_element(driver, btn)

    for _ in range(30):  # adutha page (Boarding Pass) varra varaikkum
        time.sleep(1)
        close_ad_tabs(driver)
        try:
            if driver.current_url != url_before or driver.execute_script(_AGREE_BUTTON_JS) is None:
                time.sleep(3)
                break
        except Exception:
            pass
    try:
        heading = driver.execute_script(_NEXT_PAGE_SUMMARY_JS) or ""
    except Exception:
        heading = ""
    dump_page_for_debug(driver, f"{pnr}_agree_continue")
    if driver.current_url == url_before and driver.execute_script(_AGREE_BUTTON_JS) is not None:
        return False, "Agree and Continue was clicked but the page did not change"
    msg = "Dangerous goods box ticked and Agree and Continue clicked"
    if heading:
        msg += f". Now on: {heading[:100]}"
    print("  " + msg)
    return True, msg


# Check-in click-ku apram keezha Next click panna vendiya pages (order-la)
CHECKIN_NEXT_PAGES = ("Add-ons", "Seat Selection")


def click_checkin_next_steps(driver, pnr: str, on_step=None) -> tuple:
    """Add-ons -> Next, Seat Selection -> Next. Adhukku mela pogaadhu.
    on_step(page) -> ovvoru step start aagumbodhu web page status update panna.
    Return: (ok, message, last_page_done)."""
    messages, done = [], None
    for page in CHECKIN_NEXT_PAGES:
        if on_step:
            on_step(page)
        ok, msg = click_bottom_next(driver, pnr, page)
        messages.append(msg)
        if not ok:
            return False, ". ".join(messages), done
        done = page
    return True, ". ".join(messages), done


def check_web_checkin(driver, pnr: str, wait: int = 25) -> tuple:
    """Modify keezha irukkura 'Web Checkin' tile click panni, varra check-in page-la ovvoru
    journey-oda details (date, flight, timing, Checkin closes, status, passengers) padikkum.

    Return: (state, label, message, journeys). state = available | opens | closed | unknown.
    Check-in-ah mudikkaadhu, status mattum.
    """
    windows_before = set(driver.window_handles)
    url_before = driver.current_url
    if not click_fresh(driver, lambda: find_web_checkin_button(driver, timeout=10, click_modify=False)):
        raise RuntimeError("The Web Checkin button was not found under Modify.")
    print("  'Web Checkin' click aachu, check-in page-ku wait pannuren...")

    start = time.time()
    journeys, fallback = [], None
    while time.time() - start < wait:
        time.sleep(1)
        # Pudhu IndiGo tab-la open aanaa adhukku switch (ad tab-na close, switch illa)
        if switch_to_new_indigo_tab(driver, windows_before):
            windows_before = set(driver.window_handles)
        try:
            ready = driver.execute_script("return !!document.querySelector('.wc-flight-checkin');")
        except Exception:
            ready = False
        if ready:
            time.sleep(2)  # status / passengers render aaga
            journeys = read_checkin_journeys(driver)
            break
        if time.time() - start > 6 and driver.current_url != url_before:
            fallback = classify_checkin_page(_page_text(driver), driver.current_url)
    dump_page_for_debug(driver, f"{pnr}_checkin")

    if journeys:
        state, label, message = summarize_journeys(journeys)
        print(f"  Web Check-in: {label} ({message})")
        return state, label, message, journeys
    if driver.current_url == url_before:
        return ("unknown", "Check Manually",
                "Web Checkin page did not open (page saved in downloads/debug)", [])
    if fallback:
        return (*fallback, [])
    return "unknown", "Check Manually", "Could not read the Web Check-in details (page saved in downloads/debug)", []


if __name__ == "__main__":
    pnr_input = input("Enter PNR: ").strip().upper()
    last_name_input = input("Enter Last Name: ").strip()
    status = get_booking_status(pnr_input, last_name_input, wait_for_enter=False, keep_open=True)
    chrome = status.pop("driver", None)
    if chrome is not None:
        try:
            files = open_boarding_pass(chrome, pnr_input, status["download_dir"])
            print(f"\n{len(files)} boarding pass(es) saved:")
            for saved_file in files:
                print("  " + saved_file)
        except Exception as err:
            print(f"\nBoarding pass download aagala: {err}")
        input("\nBrowser ah close panna Enter press pannunga...")
        chrome.quit()