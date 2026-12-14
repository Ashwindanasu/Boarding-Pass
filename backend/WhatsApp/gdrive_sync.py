"""
Google Drive -> local cache sync for boarding pass PDFs.

The app keeps matching / sending exactly as before (from a local folder).
This module only copies new/changed PDFs from a Google Drive folder into
config.GDRIVE_CACHE_FOLDER so the existing sync picks them up.

Setup (one time):
  1. Google Cloud Console -> enable "Google Drive API".
  2. Create a Service Account -> Keys -> Add key (JSON) -> save as credentials.json
     in the project folder (or set GDRIVE_CREDENTIALS_FILE).
  3. Share the Drive "Boarding Pass" folder with the service account email (Viewer).
  4. Set GDRIVE_FOLDER_ID to the folder's ID (from its URL).
"""
import io
import os

from werkzeug.utils import secure_filename

import config

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]


def is_configured():
    return bool(config.GDRIVE_FOLDER_ID) and os.path.isfile(config.GDRIVE_CREDENTIALS_FILE)


def _service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    creds = service_account.Credentials.from_service_account_file(
        config.GDRIVE_CREDENTIALS_FILE, scopes=SCOPES
    )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _list_pdfs(service, folder_id):
    query = f"'{folder_id}' in parents and trashed = false and mimeType = 'application/pdf'"
    files, page_token = [], None
    while True:
        resp = service.files().list(
            q=query,
            fields="nextPageToken, files(id, name, size)",
            pageSize=1000,
            pageToken=page_token,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        files.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            return files


def _download(service, file_id, dest_path):
    from googleapiclient.http import MediaIoBaseDownload

    tmp_path = dest_path + ".part"
    request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
    with io.FileIO(tmp_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    os.replace(tmp_path, dest_path)


def sync_from_drive():
    """
    Download new / changed PDFs from the Drive folder into the local cache.
    Returns dict: {"enabled": bool, "downloaded": int, "error": str | None}
    """
    if not is_configured():
        return {"enabled": False, "downloaded": 0, "error": None}

    os.makedirs(config.GDRIVE_CACHE_FOLDER, exist_ok=True)
    downloaded = 0
    try:
        service = _service()
        for f in _list_pdfs(service, config.GDRIVE_FOLDER_ID):
            local_name = secure_filename(f["name"])
            if not local_name.lower().endswith(".pdf"):
                continue
            dest = os.path.join(config.GDRIVE_CACHE_FOLDER, local_name)
            remote_size = int(f.get("size") or 0)
            if os.path.isfile(dest) and os.path.getsize(dest) == remote_size:
                continue  # already cached and unchanged
            _download(service, f["id"], dest)
            downloaded += 1
    except Exception as e:  # network / auth / permission problems
        print(f"Google Drive sync failed: {e}")
        return {"enabled": True, "downloaded": downloaded, "error": str(e)}

    return {"enabled": True, "downloaded": downloaded, "error": None}
