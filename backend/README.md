# Boarding Pass Automation

Automates the IndiGo "My Bookings" page with Selenium. Give it a PNR and last name, or upload an Excel file with many of them. For each booking it opens the boarding pass, clicks **Download**, confirms the print dialog as "Save as PDF" automatically, and saves the PDF to Google Drive (`My Drive/Boarding Pass`).

Two ways to run it:

- **`web.py`**: light-mode web page. Upload an Excel file (or add a single PNR). Each row is processed one by one, and live status is shown in a table.
- **`app.py`**: command-line version for one PNR.

## Requirements

- Python 3.10 or newer
- Google Chrome installed
- Google Drive for Desktop, so that `My Drive` is available as a folder on the PC
- Chromedriver is downloaded automatically, matched to your installed Chrome version (read from the Windows registry), and kept in `C:\BoardingPassDriver` (for example `chromedriver_157.exe`). No separate install is needed. It is kept outside `C:\Users` because antivirus such as eScan quarantines and stops programs that run from user folders. To use another folder, set the `BP_DRIVER_DIR` environment variable.

## Setup

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

## Usage

### Web page (Excel batch)

```bash
python web.py
```

Open <http://127.0.0.1:5000> and choose one of the two pages. You can switch between them any time with the tabs at the top.

- **Web Checkin** (`/web-checkin`): shows the web check-in status of each booking.
- **Boarding Pass Download** (`/boarding-pass`): downloads every passenger's boarding pass. The steps below describe this page.

Both pages have a **Bulk Upload | Single Upload** switch on the left. Bulk Upload shows only the Excel upload, and Single Upload shows only the single-booking form. Each page remembers its own choice. On Boarding Pass Download, Single Upload asks for PNR, Last Name and Sector, and the Excel file can have a **Sector** column (PNR, Last Name, Sector; without a header row, column C). When a sector is given (for example `BLR-HYD`, or `BLR` for the journey from BLR), only that journey's boarding passes are saved. The app reads the From/To airport codes printed on each boarding pass page and drops pages for other sectors. If the booking has no boarding pass for that sector, the row fails with "No boarding pass for sector …" and lists the sectors it found. Leave Sector empty to save every journey. Each page's **Download sample Excel** gives the columns that page needs.

Both pages share one queue, processed by page. Set how many Chrome windows can run at once for Web Checkin, Boarding Pass Download, and Flown in Portal Settings → Chrome Windows. A batch can mix bookings from both pages. Bookings added while a batch is running wait for the next batch.

#### Manual or Automatic

After you upload an Excel file or fill the Single Upload form, click **Verify & Checkin** (Web Checkin) or **Verify & Download** (Boarding Pass). A window asks how to run:

- **Manual**: only this step, one time. Web Checkin does the check-in only. Boarding Pass downloads only. Nothing runs after it (no boarding pass download, no WhatsApp, no Flown) and it does not check again by itself.
- **Automatic**: every next step runs by itself:
  Web check-in → boarding pass download → WhatsApp → Flown (from the Boarding Pass page: download → WhatsApp → Flown).
  - If check-in is not open, it waits until the opening time IndiGo shows, then tries again. If it is still not open, it tries again every N minutes.
  - After check-in, it waits N minutes and downloads the boarding pass. If the boarding pass is not ready, it tries again every N minutes, up to N tries.
  - Then WhatsApp is sent N minutes after the download, and Flown is checked N minutes after departure.
  - **Default Time**: uses the times saved in Settings → Automatic Time Setup.
  - **Set Time**: type your own time for every step. Used for this upload only.

An Automatic upload runs every step even if that tool is switched off in Settings.

#### Web Checkin

The left panel has two options, **Bulk Upload** and **Single Upload** (the page remembers the last one you used):

- **Bulk Upload:** upload an Excel file with the columns PNR, Last Name, Sector, Phone Number and Email ID (the sample Excel has all five). Headers such as "Mobile No" or "Email" also work. Without a header row, the columns are read in the order A = PNR, B = Last Name, C = Sector, D = Phone, E = Email.
- **Single Upload:** enter PNR, Last Name, Sector, Phone Number (10 digits, +91) and Email ID.

**Sector** picks the journey to check in, written with airport codes: `BLR-HYD`, `BLR HYD`, `blr to hyd` and `BLRHYD` all work, and `BLR` alone means the journey from BLR. The row's status is that journey's status (*Web Checkin Available*, *Opens …* or *Checkin Closed*), and only that journey is checked in, even if another journey in the booking is open. If the booking has no such sector, the row shows *Sector Not Found* with the sectors it does have. Leave Sector empty to use the first open journey.

When the app reaches IndiGo's Passenger Details page (Step 3/4), it scrolls to "Add customer details", types the phone number and email into each passenger's empty Mobile No. and Email fields (fields that already have a value are left alone), scrolls to the end of the page, ticks both boxes there (the Privacy Policy consent and the offers/deals box), and clicks **Next**. On the last step, "Things not allowed on flights" (Step 4/4), it scrolls down, ticks the box on the left ("If carrying ammunition, lithium batteries…"), and clicks **Agree and Continue**. The row then shows *Agree and Continue Clicked* and the page IndiGo opened next. The row then shows *Passenger Details Next Clicked* and the step it reached. If the booking has no phone or email, it stops on Passenger Details and shows *Phone / Email Missing*.

For each booking the app enters the PNR and last name on the same My Bookings page and clicks **Get Started**. It then waits 4 seconds, clicks **Modify**, waits 3 seconds, and clicks the **Web Checkin** tile under Modify (not the "Web Check-in / View" card on the right). On the check-in page it opens each journey tab (for example DXB → BLR and BLR → HYD) and shows these details under the booking row: flight number, date, departure → arrival time, number of passengers, **Checkin closes** time, IndiGo's check-in status text, and passenger names. Each journey gets its own status, and the booking row shows the overall status below.

If a journey is *Web Checkin Available*, the app goes one step further on that journey: it ticks the passenger boxes (**Select all**, or each passenger if that doesn't work) and clicks **Check - in**. Boxes that are already ticked are left alone, so they are never unticked. It then clicks the **Next** button in the bottom bar twice: on the Add-ons page (Step 1/4) and on the Seat Selection page (Step 2/4, keeping the seat IndiGo assigned). It never clicks the "Next : …" text at the top. It stops on Customer Details (Step 3/4) and does not go further. The row shows *Seat Selection Next Clicked* with the step it reached (for example "Step 3/4 · Customer Details"), or *Next Not Clicked* with the reason and the last step that worked. That Chrome window is **left open** on the page IndiGo shows after the click, so you can continue the check-in yourself and close the window when done. Each such booking keeps its own window, and the next booking in the queue opens a new one. Keep `web.py` running while you use those windows. Bookings that are closed, open later or fail still close their Chrome window automatically. The row then shows *Check-in Clicked* with the heading of the page IndiGo opened next, or *Check-in Not Clicked* with the reason. A copy of the page after the click is saved in `downloads/debug/`.

| Status | When |
|---|---|
| *Web Checkin Available* | The check-in page opens (passenger selection, dangerous goods consent, or a check-in URL). |
| *Opens 20 Nov 2026 10:30 hrs* | IndiGo shows when web check-in opens. The time and date are copied from the page, and the full sentence is shown under the status. |
| *Checkin Closed* | IndiGo says web check-in is closed. |
| *Already Checked In* | There is no Web Check-in button but the boarding pass is available. |
| *Failed* / *Check Manually* | The Web Check-in button was not found or the page could not be read. |

A copy of each Web Check-in page (HTML + screenshot) is saved in `downloads/debug/`.

#### Boarding Pass Download

1. Prepare an Excel file (`.xlsx`) with the columns **PNR** and **Last Name**. Click **Download sample Excel** on the page for a template. If the sheet has no header row, column A is read as the PNR and column B as the last name. Every passenger's boarding pass in the PNR is downloaded.
2. Drag the file onto the upload box, or click to choose it, then click **Verify & Download** and choose Manual or Automatic (see "Manual or Automatic" below).
3. Keep the Chrome window open. The table shows each booking as *Queued*, *Opening booking*, *Downloading*, and then one of:
   - *Saved*: the boarding passes were downloaded.
   - *Not Available Boarding Pass*: the booking opened but IndiGo has no boarding pass for it yet (for example, web check-in isn't done).
   - *Failed*: something went wrong. The reason is shown under the status.
4. Saved boarding passes can be opened or downloaded from the table. They are also in `My Drive/Boarding Pass`.

**Uploading the same Excel again** downloads only what is missing. Rows whose boarding pass is already in `My Drive/Boarding Pass` show *Already Downloaded* and are not opened again. A small spelling difference between the Excel and IndiGo's name (for example BANDLAMHAKURU / BANDATHMAKURU) still counts as the same passenger. When some passengers of a PNR are already downloaded, the app opens the booking once and clicks **Download Boarding Pass** only on the cards of the passengers that are still missing, not from the first passenger.

Rows with an invalid PNR (not 6 letters or digits) or a missing last name are marked *Failed* and skipped. Use **Single PNR** to add one booking without an Excel file.

### Command line

```bash
python app.py
```

Enter the PNR and last name when prompted. Press Enter in the terminal to close the browser when done.

## Output

- **Automatic print:** Chrome runs with `--kiosk-printing` and "Save as PDF" as the default destination. When IndiGo's **Download** opens the print dialog, it completes on its own and no **Print** click is needed.
- **Folder:** `C:\Users\<you>\My Drive\Boarding Pass` (Google Drive mirror mode) or `G:\My Drive\Boarding Pass` (stream mode). Google Drive syncs it to the cloud. To use a different folder, set the `BP_SAVE_DIR` environment variable. If Google Drive isn't installed, files go to the project's `downloads/` folder.
- **Every passenger in the PNR:** the itinerary's **Passengers and Add-ons** section has a **Download Boarding Pass** link on each passenger card. The app clicks every link in turn, saves that passenger's boarding pass, closes the boarding pass tab, and goes back for the next one.
- **One file per passenger:** IndiGo's **Download** saves only the passenger whose boarding pass is on screen. When the itinerary has only one link, the app saves that passenger and then opens each remaining passenger (by clicking their name tab or the carousel **Next** arrow) and downloads their boarding pass too. A copy of the boarding pass page (HTML + screenshot) is saved in `downloads/debug/` so selectors can be fixed if IndiGo changes the page.
- **All passengers in one PDF:** if a downloaded PDF contains several passengers, it is split by passenger, and each passenger's boarding pass is saved as its own file. The app reads the `LASTNAME/FIRSTNAME MR` text at the top left of each boarding pass in the PDF. Pages without a name, such as the dangerous-goods page, stay with the passenger before them.
- **All journeys:** a return trip or connecting flight has one **Boarding Pass** button per journey. The app clicks each one in turn, downloads it, and goes back to the itinerary for the next. If the boarding pass page offers passenger checkboxes or **Select All**, every passenger is selected before **Download** is clicked. Marketing and terms checkboxes are left alone. A boarding pass that was already saved (same passenger and flight) is skipped.
- **File name:** `<Full Name>_<PNR>_<Sector From>.pdf`. The full name comes from the `LASTNAME/FIRSTNAME` on the boarding pass, written first name first. Sector From is the departure airport code printed on the boarding pass. For example, `SANJIVA/GIRISHCHAND MR` on PNR `O6K18L` flying DXB → BLR becomes `Girishchand Sanjiva_O6K18L_DXB.pdf`. A return flight gets its own departure code, such as `Girishchand Sanjiva_O6K18L_BLR.pdf`. If the name already exists, `_2`, `_3`, … is added. If no name is found, the file is named `<PNR>_<Sector From>.pdf`.

## Project structure

```
app.py            Selenium automation (booking lookup, Download, auto print to PDF, save)
web.py            Flask web app: Excel upload, queue worker, light-mode UI
downloads/        Temporary per-booking Chrome download folders
requirements.txt  Python dependencies
```

## Notes

- The CSS/XPath selectors at the top of `app.py` depend on the IndiGo website's layout. If the site changes, update them there.
- If the automatic login fails, the row shows *Action needed*. Type the PNR and last name in the open Chrome window within 2 minutes and the run continues.
- **Retries:** on both pages, a booking that fails is tried again from the start in a fresh Chrome window, up to 3 attempts in total. A booking that succeeds is not repeated, and neither are real IndiGo answers such as *Not Available*, *Opens …* or *Checkin Closed*. The row shows "Attempt 2/3" while retrying, and "Failed after 3 attempts. Last error: …" if all three fail. On Web Checkin, the Chrome window of a failed attempt is closed before the next attempt; after the third failure the window stays open so you can look at it.
- **Chrome windows at a time:** each booking runs in its own Chrome window, which closes when that booking (including its retries) is finished. Set the simultaneous window limits for Web Checkin, Boarding Pass, and Flown in Portal Settings → Chrome Windows (1–15 each). The same PNR never runs in two Chrome windows at once.
- How it works: Selenium can only talk to one tab at a time, so `tabs.py` gives each booking a "tab driver" that takes a shared lock and switches to its own window for every command. Waiting (typing delays, page loads) happens outside the lock, so the bookings progress in parallel. Only one window at a time uses Chrome's automatic "Save as PDF" print, because all windows share the same save folder.
- Inside a batch, the bookings start 2–4 seconds apart, and there is a short pause between batches, so IndiGo is less likely to block the automation.
- **Advertisement tabs:** IndiGo pages sometimes open an ad in a new tab (for example a hotel booking site). The app blocks pop-ups to other sites from IndiGo pages, and closes any non-IndiGo tab that still opens, without switching to it, so the IndiGo tab stays in front. It only switches to a new tab when that tab is an IndiGo page (for example a boarding pass opened in a new tab).
- Each booking uses a fresh temporary Chrome profile. No cookies or login from your normal Chrome profile are used.
