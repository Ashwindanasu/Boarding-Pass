# AshFlyer

```
BP_Portal\
  frontend\   pages only (HTML / CSS / JS)   -> Cloudflare Pages: https://ashflyer.pages.dev
  backend\    Python apps on this PC         -> one address: backend\api_server.py (port 8800)
  .venv\      Python packages (used by backend)
  tools\      Node.js + Cloudflare "wrangler" (uploads to Cloudflare, updates the link)
  run_all.bat               start everything
  deploy_frontend.bat       upload the frontend folder to https://ashflyer.pages.dev (after a page change)
  Install_AutoStart.bat     start AshFlyer with Windows (Remove_AutoStart.bat to stop that)
```

```
 Browser ──► FRONTEND (frontend\)          also served on this PC at http://127.0.0.1:8800
               │  data calls only
               ▼
            BACKEND  backend\api_server.py  (port 8800, login token)
               ├─ /bp/...      Web Checkin + Boarding Pass   backend\web.py          (5000)
               ├─ /wa/...      WhatsApp Sender               backend\WhatsApp\app.py (5050)
               ├─ /flown/...   Flown                          backend\Flown\web.py    (5100)
               └─ /portal/...  Settings + Assistant           backend\portal.py       (8000)
```

## Frontend (`frontend\`)
| Page | File |
|---|---|
| Login | `login.html` |
| Top bar + tabs | `index.html` |
| Web Checkin / Boarding Pass | `checkin.html`, `boarding-pass.html` |
| WhatsApp Sender | `whatsapp\index.html`, `whatsapp\send-message.html`, `whatsapp\history.html` |
| Flown | `flown.html` |
| Settings | `settings.html` |

- `assets\js\ash.js` is loaded first on every page. It sends every data call to the backend with the login token.
- `config.js` holds the backend address. Leave `backend` empty unless you have your own domain. `linkUrl` is filled in by `cloud_link.py setup`.

## Backend (`backend\`)
- `api_server.py` is the only address the frontend uses. It handles login (token, 7 days), allows only the AshFlyer websites, and passes calls to the 4 apps.
- Settings and secrets live in `backend\.env`. Data lives in `backend\data`, `backend\Uploaded excel`, and so on.
- `run_all.bat` starts everything. It also starts one Cloudflare tunnel for port 8800, and `cloud_link.py` tells the Pages frontend the new tunnel address every time.

## One-time Cloudflare setup
1. Add `CF_ACCOUNT_ID` and `CF_API_TOKEN` to `backend\.env`. The token needs: Account > Workers Scripts > Edit.
2. Run `.venv\Scripts\python.exe backend\cloud_link.py setup`.
3. In the Cloudflare dashboard, go to Workers & Pages > Create > Pages > Upload assets. Name the project `ashflyer` and upload the `frontend` folder.
4. Double-click `Install_AutoStart.bat`.

After you change a frontend page, upload the `frontend` folder again (Pages > ashflyer > Create deployment).
