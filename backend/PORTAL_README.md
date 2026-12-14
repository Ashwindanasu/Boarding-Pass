# BP – All projects in one place

Everything is in this one folder, `D:\Projects\BP_Portal\`:

| Folder / file | App | Port |
|---|---|---|
| `web.py`, `app.py`, `tabs.py` | Boarding Pass (Web Check-in + BP Download) | 5000 |
| `WhatsApp\` | WhatsApp Sender (copied from `Waas Project\whatsapp_tool`) | 5050 |
| `Flown\` | Flown Checker (copied from `D:\Projects\Flown`) | 5100 |
| `portal.py`, `auth.py`, `automation.py` | One page with a tab for each app, Login and Settings | 8000 |

## Run (one command)

```powershell
python D:\Projects\BP_Portal\run_all.py
```

or double-click **`run_all.bat`**. This one command:

1. creates `.venv` and installs the packages if needed (first time only, a few minutes),
2. stops an old copy of these apps if one is still holding the ports,
3. starts all three apps and the portal, and opens **http://127.0.0.1:8000** in the browser.

Logs from all apps show in the same window, prefixed `[BP]`, `[WhatsApp]` or `[Flown]`.
**Ctrl+C** in that window, or closing it, stops everything.

## Login and Settings

http://127.0.0.1:8000 opens a login page first. The tabs show only after you log in.

- First login: **Admin / Password@123**. Change it in **Settings** (top right).
- **Settings** has four menu items: **1. Automatic Time Setup**, **2. Records** (uploads, passenger statuses, and Activity), **3. Change Password**, and **4. Chrome Windows**.
- Users are stored in SQL Server, in table **`dbo.settings_users`** of the WhatsApp tool's database (`WhatsApp_Sender_Demo` on `STS-D1047`; connection settings in `WhatsApp\config.py`). Passwords are hashed. The table is created automatically on first start.
- `.portal_secret` keeps you logged in across restarts. Keep it private.
- If SQL Server is not reachable, the login page says so. Start SQL Server and try again.
- Forgot every password? Run `DELETE FROM dbo.settings_users` in SQL Server and restart. The default user (`Admin` / `Password@123`) is created again.
- The login protects the portal only. The apps on their own ports (5000 / 5050 / 5100) are still open without login.

## Automatic Time Setup

Settings → **Automatic Time Setup**. Each app can be switched ON / OFF, and each time can be set in minutes or hours.

Settings → **Chrome Windows** sets how many bookings Web Checkin, Boarding Pass, and Flown can process at the same time (1–15 windows per app). These limits apply to new work. The Flown upload page no longer has a separate parallel-window setting.

| App | What happens automatically |
|---|---|
| **Web Checkin** | A row that is **Opens Later** waits until web check-in opens (time read from IndiGo), then checks in automatically N minutes later. The row shows the reason, e.g. "Web check-in opens 24 Nov, 11:46 AM — automatic check-in at 11:51 AM". If IndiGo shows no opening time, it checks again every N minutes. |
| **Boarding Pass** | A row that is **Not Available Boarding Pass** is checked again every N minutes (e.g. every 1 hour), up to the set number of times. When it becomes available it is downloaded. |
| **WhatsApp (WaaS)** | When a new Excel appears in `Success Download BP` (boarding passes downloaded), the WhatsApp message with the PDF is sent N minutes later, using the same checks as the Send Message page. Each Excel is sent once. Only Excel files saved after WhatsApp auto-send was switched ON are sent. |
| **Flown** | The departure date and time are read from each downloaded boarding pass PDF. N minutes after departure, Flown / Un-Flown is checked and saved to the Flown master results. Failed checks are retried. |

**Records** lists every uploaded file (Web Checkin or Boarding Pass, Excel or Single Upload): ID (automatic, #1001, #1002, ...), File Name, Upload Time, Count, and the status of each step: Check-in / Boarding Pass / WaaS = Success, Pending or Failed; Flown = Flown, UnFlown, Pending or Failed. Click **Failed** to see the reason. **Action**: **View** (each passenger and their statuses), **Edit** (rename the file, correct PNR / names / sector / phone, or remove a passenger), **Delete** (removes the file from Records). **Activity** shows every step the timers took, newest first.

Database: everything is stored in SQL Server (same database as the WhatsApp tool). All the table queries are in **`database\automation.sql`**. You can run it yourself in SSMS; the apps also run it on start. It is safe to run again.

| Table | Holds |
|---|---|
| `dbo.settings_users` | Login users |
| `dbo.settings_options` | Automatic Time Setup values (minutes) |
| `dbo.settings_records_activity` | Records |
| `dbo.whatsappsender_automatic_files` | Which Success Download BP Excel files were auto-sent |
| `dbo.flown_automatic_checks` | Passengers waiting for the Flown check (with departure time) |
| `dbo.settings_records_files` | Records: each uploaded file (FileId is automatic) |
| `dbo.settings_records_passengers` | Records: passengers of each file |
| `dbo.settings_records_status` | Records: latest status + reason of each passenger in every step |

Notes:
- Web Checkin / Boarding Pass rows are kept in the Boarding Pass app's memory. Keep `run_all.bat` running; after a restart, upload the Incomplete Excel again and the timers start again. Clicking **Clear finished** also removes waiting rows.
- WhatsApp auto-send uses the default message text (`DEFAULT_MESSAGE_CONTENT` in `WhatsApp\config.py`) and needs the public PDF link (Cloudflare tunnel or `PUBLIC_APP_URL`), like a manual send.
- The Flown check opens a Chrome window, like a manual check. It waits while a manual Flown job is running.

## Notes

- The WhatsApp tool's "Success Download BP" button now points to `Success Download BP` in this folder.
- The WhatsApp tool still needs its SQL Server (`STS-D1047`). Settings are in `WhatsApp\config.py`.
- If a port is already in use, `run_all.py` stops and says which one. Close the old app window and run again.
- To run one app alone: Boarding Pass is `.venv\Scripts\python.exe web.py` in this folder; for WhatsApp / Flown, `cd` into its folder and run `..\.venv\Scripts\python.exe app.py` (WhatsApp) or `..\.venv\Scripts\python.exe web.py` (Flown).

## AeroPass Assistant (chat button, bottom right)

Click the round chat button in the bottom-right corner and ask how to use any tab. Answers are short and in simple English. The quick-question buttons change with the open tab.

- **Without a Claude API key** it answers from a built-in list of common questions (works offline).
- **With a Claude API key** it uses Claude and can answer any question about AeroPass. Put the key in `claude_api_key.txt` in this folder (only the key, one line), or set the `ANTHROPIC_API_KEY` environment variable, then restart `run_all.bat`.
- To change what it knows, edit `KNOWLEDGE` and `FAQ` in `assistant.py`.
