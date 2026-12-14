# WhatsApp Sender Tool

Frontend: HTML / CSS / JavaScript  
Backend: Python (Flask)  
Database: XAMPP MySQL/MariaDB — database `aeropass` (see section 6)

---

## 1. Default WaaS Credential

The Mapping Page has been removed. The application uses your default WaaS credential automatically:

- **API URL**: `https://cpanel.tesepr.com/WEBAPI/api/Waas/WAASAgentMessageSend`
- **Product**: `TRAVRAYSINDIA`
- **MapId**: `20261104180148`
- **FileName**: `Boardingpass`
- **Header**: `https://crm.tesepr.com//FileAttachment/Attachment_Zip/10098_1/3W6P_Sample.pdf`

---

## 2. Navigation

- **Dashboard (`/`)**: Real-time stats of messages sent, boarding passes available, uploaded PDFs, and recent sending logs.
- **Send Message (`/send-message`)**: Pre-filled default account `TRAVRAYSINDIA`, Excel upload with automatic filtering, PDF upload dropzone, matched recipient review table, and WhatsApp sender.
- **History (`/history`)**: Full log of all WhatsApp messages sent with delivery status, recipient name, phone, PDF file, and timestamp.

---

## 3. Boarding Pass Matching & Duplicate Prevention Rules

### File Name Format:
```text
SPNR_LAST5DIGITS.pdf
Example: AB12CD_43210.pdf
```
- `SPNR` = 4–15 letters/numbers (e.g. `AB12CD`, `SPNR10001`), case does not matter.
- `LAST5DIGITS` = last 5 digits of the passenger's phone number.
- Files in any other name format (including the old `DD-MM-YYYY_SECTOR_LASTNAME_LAST5DIGITS.pdf`) are ignored.

### Excel Columns:
- `First Name`
- `Last Name`
- `Phone Number` (e.g. `9677243210`)
- `SPNR` (e.g. `AB12CD`) — header may also be `PNR`
- Optional: `Sector`, `Date` (only used for the `{sector}` / `{date}` message variables)

### Matching & Filtration:
A passenger matches a boarding pass **only when both values match**:
1. `SPNR` (SPNR in Excel == SPNR in PDF name)
2. `Last5Digits` (Last 5 digits of phone `43210` == `43210` in PDF name)
3. **PDF has not been sent yet** (`IsSent = 0` and not recorded in history as `Success`).

### Strict Duplicate Prevention:
- If Excel has 200 records and only 50 matching PDFs are uploaded, **only those 50 will show** in the "After Filtration" count and table.
- Once those 50 messages are sent, each PDF is marked `IsSent = 1` and logged in history.
- **Re-uploading the same Excel file:** The 50 already-sent passengers will **never match again** and will **never receive duplicate messages**.

---

## 4. How to Run

```bash
cd "c:\Users\STS\Desktop\Waas Project\whatsapp_tool"
.\venv\Scripts\python.exe app.py
```

Open `http://localhost:5050` in your web browser.

---

## 5. PDF Attachment Delivery (IMPORTANT)

WhatsApp downloads each passenger's boarding pass PDF from a **public URL** and delivers it
to the customer as a **PDF attachment**. `localhost` is not reachable by WhatsApp.

Set `PUBLIC_APP_URL` to the public internet address of this app, e.g. using Cloudflare Tunnel:

```powershell
cloudflared tunnel --url http://localhost:5050      # copy the https://xxxx.trycloudflare.com URL
$env:PUBLIC_APP_URL = "https://xxxx.trycloudflare.com"
.\venv\Scripts\python.exe app.py
```

Before every send, the app checks that the PDF URL actually returns a PDF. If not, the
record is marked **Failed** with the reason (instead of falsely showing Success).

---

## 6. Database (XAMPP MySQL)

All data (Excel uploads, Excel rows, boarding pass PDFs, sent messages, whatsappsender_accounts) is stored in the
local **XAMPP MySQL** database **`aeropass`** — tables `whatsappsender_excel_uploads`, `whatsappsender_excel_rows`,
`whatsappsender_pdfs`, `whatsappsender_history`, `whatsappsender_accounts`.

- Start **MySQL** in the XAMPP Control Panel before running the app.
- The database and tables are created automatically at app start (`db.init_db()` runs `schema_mysql.sql`).
- View / edit the data at **http://localhost/phpmyadmin** → `aeropass`. Ready-made queries: `view_records.sql`.
- Connection settings (optional env vars, used by `..\dbconn.py`): `MYSQL_HOST` (127.0.0.1), `MYSQL_PORT` (3306),
  `MYSQL_USER` (root), `MYSQL_PASSWORD` (empty), `MYSQL_DATABASE` (aeropass).
- `schema.sql` is the old SQL Server schema, kept for reference only.
