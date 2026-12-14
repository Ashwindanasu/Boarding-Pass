"""
Excel upload errors - correct, simple reason (Web Checkin, Boarding Pass, WhatsApp, Flown ellaathukkum).

  ext_error(name)            -> file type thappu-na reason, illana ""
  open_error(data, exc)      -> Excel open aagalai-na correct reason
  empty_sheet_error(wb)      -> first sheet kaali-na reason (data vera sheet-la irundhaa adhaiyum sollum)
"""
import zipfile

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # pazhaya .xls / password potta Excel


def ext_error(name: str, allowed=(".xlsx", ".xlsm")) -> str:
    low = (name or "").lower()
    if not low:
        return "No file selected. Choose an Excel (.xlsx) file."
    if low.endswith(allowed):
        return ""
    if low.endswith(".xls"):
        return ("This is an old Excel file (.xls). Open it in Excel → File → Save As → "
                "'Excel Workbook (.xlsx)', then upload the new file.")
    if low.endswith(".csv"):
        return ("This is a CSV file, not an Excel file. Open it in Excel → File → Save As → "
                "'Excel Workbook (.xlsx)', then upload the new file.")
    if low.endswith((".pdf", ".doc", ".docx", ".txt", ".png", ".jpg", ".jpeg")):
        return f"'{name}' is not an Excel file. Upload the Excel (.xlsx) file with the passenger list."
    return f"'{name}' is not an Excel file. Only .xlsx Excel files can be uploaded."


def open_error(data: bytes, exc: Exception) -> str:
    """Excel open pannumbodhu vandha error -> user-kku puriyura reason."""
    if not data:
        return "The file is empty (0 KB). Check the file and upload it again."
    if data[:8] == OLE_MAGIC:
        return ("This Excel is password-protected or saved in the old .xls format. Open it in Excel, remove the "
                "password (File → Info → Protect Workbook) and Save As 'Excel Workbook (.xlsx)'.")
    if not data.startswith(b"PK"):
        head = data[:200].lstrip().lower()
        if head.startswith((b"<!doctype", b"<html", b"<table")):
            return ("This file is a web page saved as .xlsx, not a real Excel file. Open it in Excel and "
                    "Save As 'Excel Workbook (.xlsx)'.")
        return ("This file is not a real Excel file (it may be a CSV or another file renamed to .xlsx). "
                "Open it in Excel and Save As 'Excel Workbook (.xlsx)'.")
    if isinstance(exc, zipfile.BadZipFile):
        return ("The Excel file is damaged or was not fully downloaded. Download / save it again, "
                "open it once in Excel to check, then upload.")
    if isinstance(exc, PermissionError):
        return "The Excel file is open in another program. Close it in Excel and upload again."
    text = str(exc).splitlines()[0][:150] if str(exc) else type(exc).__name__
    return (f"Excel could not read this file ({text}). Open it in Excel, Save As 'Excel Workbook (.xlsx)' "
            "and upload again.")


def empty_sheet_error(wb) -> str:
    """First sheet-la data illa-na reason; vera sheet-la data irundhaa adhoda peyar sollum."""
    try:
        sheets = wb.worksheets
    except Exception:
        return "The Excel file has no data."
    first = sheets[0].title if sheets else "Sheet1"
    for ws in sheets[1:]:
        try:
            if any(any(v not in (None, "") for v in row) for row in ws.iter_rows(max_row=5, values_only=True)):
                return (f"The first sheet '{first}' is empty, but sheet '{ws.title}' has data. "
                        f"Move the data to the first sheet (or delete '{first}'), save and upload again.")
        except Exception:
            continue
    return f"The Excel file is empty: sheet '{first}' has no rows. Add the passenger rows and upload again."
