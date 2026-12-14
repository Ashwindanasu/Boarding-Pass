import os
import re
from datetime import datetime

# Boarding pass PDF name format: SPNR_LAST5DIGITS.pdf
#   SPNR  = 4-15 letters/numbers, e.g. AB12CD or SPNR10001
#   LAST5 = last 5 digits of the passenger's phone number
# e.g.: SPNR10001_36245.pdf
FILENAME_FORMAT = "SPNR_LAST5DIGITS.pdf"
FILENAME_RE = re.compile(r"^(?P<spnr>[A-Za-z0-9]{4,15})_(?P<last5>\d{5})$")


def normalize_pdf_name(value):
    """
    File name from the Excel "File Name" column -> the PDF name to look for.
    'SPNR10001_36245'  -> 'SPNR10001_36245.pdf'
    ' Girija Pass.PDF' -> 'Girija Pass.PDF'
    Folder paths are stripped ('C:\\x\\a.pdf' -> 'a.pdf').
    """
    if value is None:
        return ""
    name = str(value).strip().strip('"').strip()
    name = re.split(r"[\\/]", name)[-1].strip()
    if not name:
        return ""
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def normalize_spnr(value):
    """'ab12cd ' -> 'AB12CD' (trimmed, upper-case, spaces removed)."""
    if value is None:
        return ""
    return re.sub(r"\s+", "", str(value)).upper()


def parse_boarding_pass_filename(filename):
    """
    Parses SPNR_LAST5DIGITS.pdf
    Returns {"spnr": "AB12CD", "last5": "43210"} or None if the name is invalid.
    """
    name_no_ext, ext = os.path.splitext(filename)
    if ext.lower() != ".pdf":
        return None

    m = FILENAME_RE.match(name_no_ext.strip())
    if not m:
        return None

    return {
        "spnr": m.group("spnr").upper(),
        "last5": m.group("last5"),
    }


def parse_from_sector(sector_raw):
    """
    Extracts the origin / departure sector.
    'MAA - BLR' -> 'MAA'
    'MAA / BLR' -> 'MAA'
    'MAA' -> 'MAA'
    """
    if not sector_raw:
        return ""
    parts = re.split(r"[-–—/]", str(sector_raw))
    return parts[0].strip().upper() if parts else str(sector_raw).strip().upper()


def clean_phone_str(phone):
    """Strips trailing .0 from openpyxl float values and trims."""
    if phone is None:
        return ""
    if isinstance(phone, float):
        phone = int(phone)
    s = str(phone).strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s


def last5_digits(phone):
    """Extracts the last 5 numeric digits from a phone number."""
    cleaned = clean_phone_str(phone)
    digits = re.sub(r"\D", "", cleaned)
    return digits[-5:] if len(digits) >= 5 else digits


def format_whatsapp_phone(phone):
    """
    Formats recipient number for WhatsApp WaaS API.
    Example: '9677202156' -> '919677202156'
    """
    cleaned = clean_phone_str(phone)
    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return ""
    if len(digits) == 10:
        return "91" + digits
    if len(digits) == 11 and digits.startswith("0"):
        return "91" + digits[1:]
    return digits


def parse_excel_date(value):
    """
    Normalizes Excel date cells to 'YYYY-MM-DD' string.
    Handles datetime/date objects, floats/ints from Excel, and text strings.
    """
    if value is None:
        return None
    if hasattr(value, "date"):
        return value.date().strftime("%Y-%m-%d")
    if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
        return f"{value.year:04d}-{value.month:02d}-{value.day:02d}"

    text = str(value).strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None
