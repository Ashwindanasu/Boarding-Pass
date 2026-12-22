import json
import os
import time
import requests
import config
from matcher import format_whatsapp_phone


def check_pdf_url(url):
    """
    Verifies the PDF can be downloaded from the internet before sending.
    WhatsApp fetches the document from this URL; if it fails, the message is
    silently not delivered even when the WaaS API replies "success".
    Returns None if OK, otherwise an error string.
    """
    if "localhost" in url or "127.0.0.1" in url:
        return f"PDF URL is local ({url}); WhatsApp cannot download it. Use a public URL."
    last_exc = None
    for attempt in range(3):  # a fresh tunnel URL can take a few seconds to come up
        try:
            r = requests.get(url, stream=True, timeout=20)
            ctype = r.headers.get("Content-Type", "")
            r.close()
            if r.status_code != 200:
                return f"PDF not reachable (HTTP {r.status_code}): {url}"
            if "pdf" not in ctype.lower() and "octet-stream" not in ctype.lower():
                return f"URL did not return a PDF (Content-Type: {ctype}): {url}"
            return None
        except requests.exceptions.ConnectionError as exc:
            last_exc = exc
            time.sleep(3)
        except Exception as exc:
            return f"PDF URL check failed: {exc}"
    return (f"Public tunnel URL is not reachable ({url}). Restart the app so a fresh "
            f"Cloudflare tunnel is created. Details: {last_exc}")


def send_whatsapp_message(
    to_phone,
    header_url=None,
    file_name=None,
    message=None,
    api_url=None,
    map_id=None,
    product_name=None,
    var_values=None,
):
    """
    Sends WhatsApp message via WaaS Agent Message Send API.
    
    Default endpoint:
    POST https://cpanel.tesepr.com/WEBAPI/api/Waas/WAASAgentMessageSend
    
    JSON Payload matching exact working curl:
    {
        "To": "919677202156",
        "MapId": "20261104180148",
        "Header": "https://crm.tesepr.com//FileAttachment/Attachment_Zip/10098_1/3W6P_Sample.pdf",
        "FileName": "Boardingpass",
        "Product": "TRAVRAYSINDIA",
        "Userid": "",
        "Variable": [],
        "Button": [],
        "country_code": "",
        "Entry_Type": ""
    }
    
    Returns: (success: bool, info: str)
    """
    clean_to = format_whatsapp_phone(to_phone)
    if not clean_to:
        return False, f"Invalid recipient phone number: {to_phone}"

    config.apply_settings()
    if config.DEMO_MODE:
        return True, f"Simulated send to {clean_to} (DEMO_MODE=1)"

    api_url = api_url or config.DEFAULT_API_URL
    doc_header = header_url or config.DEFAULT_HEADER_URL
    doc_name = file_name or config.DEFAULT_FILE_NAME
    map_id = map_id or config.DEFAULT_MAP_ID
    product_name = product_name or config.DEFAULT_PRODUCT

    # Header (Settings > WhatsApp Setup): pdf = Boarding Pass PDF, none = PDF illa (text only),
    # auto = first PDF oda; template "Header Mismatch" sonnaa PDF illaama thirumba anuppum.
    htype = header_type(map_id)
    if htype == "none":
        doc_header, doc_name = "", ""

    payload = {
        "To": clean_to,
        "MapId": map_id,
        "Header": doc_header,
        "FileName": doc_name,
        "Product": product_name,
        "Userid": config.DEFAULT_USER_ID,
        "Variable": [],
        "Button": [],
        "country_code": config.DEFAULT_COUNTRY_CODE,
        "Entry_Type": config.DEFAULT_ENTRY_TYPE,
    }

    ok, info = _send_payload(api_url, payload, map_id, var_values)
    if not ok and htype == "auto" and payload["Header"] and _is_hdr(info):
        payload["Header"], payload["FileName"] = "", ""
        ok, info = _send_payload(api_url, payload, map_id, var_values)
        if ok:
            info = "Sent without PDF (this template has no document header). " + str(info)
    if not ok and _is_hdr(info):
        info = str(info) + (" - this template's header is not " + ("a PDF Document" if payload["Header"] else "empty") +
                            ". Settings > WhatsApp Setup > Manage: change Header to " +
                            ("No header or Both (Auto)." if payload["Header"] else "Document (PDF) or Both (Auto)."))
    return ok, info


def _is_hdr(info):
    return "header mismatch" in str(info or "").lower()


def _send_payload(api_url, payload, map_id, var_values):
    """Oru payload anuppum. Variable illaadha template (20261104180148) = []. Variable irukkura template-ku
    [] anuppuna "Template Body Count Mismatch" -> 0..6 variables try (count thappaana WaaS message anuppaadhu -
    customer-ku extra message pogaadhu). Correct count-ah MapId-ku nyaabagam (.template_vars.json)."""
    known = _vars_count(map_id)
    variables = _vars(var_values, known)
    payload["Variable"] = variables
    ok, info = _post(api_url, payload)
    if ok or not _is_mismatch(info):
        if ok and known is None:
            _vars_save(map_id, 0)
        return ok, info
    for n in range(0, 7):
        if n == len(variables):
            continue
        payload["Variable"] = _vars(var_values, n)
        ok, info = _post(api_url, payload)
        if not _is_mismatch(info):
            _vars_save(map_id, n)
            return ok, info
    return False, ("WaaS API Error: Template Body Count Mismatch - Mapping ID " + str(map_id) +
                   " template needs more than 6 variables. Use another Mapping ID.")


def header_type(map_id):
    """Settings > WhatsApp Setup > Header: 'pdf' (Boarding Pass PDF, default), 'none' (text only) or 'auto' (PDF, else text only)."""
    try:
        import db
        r = db.query_one("SELECT Header FROM settings_wa_headers WHERE MapId = ?", (str(map_id),))
        return (r or {}).get("Header") or "pdf"
    except Exception:
        return "pdf"


_VARS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".template_vars.json")


def _is_mismatch(info):
    return "count mismatch" in str(info or "").lower()


def _vars_count(map_id):
    try:
        with open(_VARS_FILE, encoding="utf-8") as f:
            v = json.load(f).get(str(map_id))
        return int(v) if v is not None else None
    except Exception:
        return None


def _vars_save(map_id, n):
    try:
        try:
            with open(_VARS_FILE, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            d = {}
        if d.get(str(map_id)) != n:
            d[str(map_id)] = n
            with open(_VARS_FILE, "w", encoding="utf-8") as f:
                json.dump(d, f, indent=1)
    except Exception:
        pass


def _vars(values, n):
    """Template {{1}}..{{n}}-ku passenger values (order: Name, PNR, Sector, Date, Phone); kuraivaa irundhaa '-'."""
    vals = [str(v).strip() or "-" for v in (values or [])]
    n = n or 0
    return (vals + ["-"] * n)[:n]


def _post(api_url, payload):
    headers = {
        "Content-Type": "application/json"
    }

    try:
        resp = requests.post(api_url, json=payload, headers=headers, timeout=30)

        if resp.status_code in (200, 201, 202):
            try:
                res_data = resp.json()
                str_status = res_data.get("strStatus")
                str_error = res_data.get("strError", "")

                # strStatus "01" = Success in WaaS API
                if str_status == "01" or "successfully" in str_error.lower():
                    return True, str_error or "Message Sent Successfully"
                else:
                    return False, f"WaaS API Error: {str_error or 'Status 00 (Rejected)'}"
            except Exception:
                return True, f"HTTP {resp.status_code}: {resp.text[:200]}"

        return False, f"API HTTP {resp.status_code}: {resp.text[:300]}"
    except Exception as exc:
        return False, f"Network/API Error: {exc}"
