import json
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

    # For approved template MapId 20261104180148:
    # This template is fixed in Meta and expects 0 body parameters.
    # Sending any variable will result in "Template Body Count Mismatch".
    # Therefore, Variable must be [] as specified in the official cURL.
    variables = []

    payload = {
        "To": clean_to,
        "MapId": map_id,
        "Header": doc_header,
        "FileName": doc_name,
        "Product": product_name,
        "Userid": config.DEFAULT_USER_ID,
        "Variable": variables,
        "Button": [],
        "country_code": config.DEFAULT_COUNTRY_CODE,
        "Entry_Type": config.DEFAULT_ENTRY_TYPE,
    }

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
