# Registration Printing System

Reads the **Banquet Forecast** spreadsheet and prepares one participant
registration register per company for the next day, so you can review and print
them to the **4th floor** printer.

## Daily use

1. Double-click **`Start Printing System.bat`**.
   The dashboard opens at <http://localhost:8756>.
2. Download the Banquet Forecast from Google Sheets into `Downloads`
   (File > Download > Microsoft Excel).
   The system notices it within about 20 seconds and prepares the batch.
   You can also click **Prepare batch** at any time.
3. Look at the cards, click **Preview** / **Preview all** to check the pages.
4. Choose **Landscape** (default) or **Portrait**, tick the registers you want,
   choose **One-sided** or **Two-sided**, then click **Approve & Print**.

Nothing is printed until you click **Approve & Print**.
Changing orientation saves the setting immediately, but the prepared batch
becomes stale. Click **Prepare batch** again before printing.

A scheduled check also runs every day at **15:00** while the app is open. It only
prepares the batch — it never prints by itself.

## What it does

- Finds the newest spreadsheet in the watched folders that looks like the
  forecast (has `COMPANY`, `MEETING ROOM` / `NUMBER OF PAX` and dated blocks).
  Any other spreadsheet is ignored.
- Collects every booking for the target date (default: tomorrow).
- Groups bookings by company, sums the pax, and builds one register per company.
- Copies the Word template and changes only:
  - the meeting title (`<COMPANY> MEETING`, uppercase)
  - the date (`2ND DECEMBER 2026.`)
  - the numbered rows, padded to full-page capacity (10 on page 1, then 15 on
    each continuation page; any extra rows are left blank)
  The venue line and all formatting stay exactly as in the template.
- Converts the documents to PDF with Microsoft Word and waits for your approval.

Each register is its own print job, so two-sided printing pairs pages inside one
register and never mixes two companies on one sheet.

## Settings

Edit `config.yaml`:

| Setting | Meaning |
|---|---|
| `printing.printer` | Printer name (currently `4th floor`) |
| `printing.paper` / `printing.orientation` | Paper and orientation (`landscape` or `portrait`) applied to the printer's saved defaults before each run |
| `printing.duplex` | Default sides; the dashboard toggle overrides it per run |
| `schedule.daily_prepare` | Auto-prepare time (default `15:00`) |
| `source.watch_dirs` | Folders scanned for a new forecast |
| `register.meeting_suffix` | Text added after the company name (` MEETING`) |
| `register.company_upper` | Uppercase the meeting title |

Use the dashboard orientation selector to change orientation while the app is
running. Existing `printing.landscape` values remain supported; new settings
should use `printing.orientation`.

## Files

Operational inputs, print history, logs, and generated files are local data and
are intentionally excluded from source control. The required blank Word
template is included; participant documents, forecast spreadsheets, databases,
logs, and generated registers are not.

```
app.py                  entry point (dashboard + background watcher)
config.yaml             settings
templates/register.docx the Word template
output/<date>/registers PDFs for each day
output/<date>/_work     intermediate Word files
data/printing.db        print history (prevents accidental reprints)
data/inbox              archived copy of each forecast used
logs/printing.log       activity log
```

## Notes

- Microsoft Word is required (it is already installed on this PC). If Word is
  open, the system uses that instance and leaves it open.
- The Konica Minolta driver ignores paper size, orientation and two-sided
  settings sent per job, so before every print run the system sets the
  printer's saved defaults to **A4** in the batch's orientation and with the
  selected sides. After a two-sided run it puts the printer back to one-sided
  without changing orientation. SumatraPDF's `disable-auto-rotation` option
  must not be used with this Konica driver: it rotates page contents instead
  of setting the paper orientation.
- Registers keep the same numbering in either orientation: rows 1–10 are on
  page 1, rows 11–25 on page 2, rows 26–40 on page 3, and each later page
  contains up to 15 rows.
- If a build ever hangs, click **Prepare batch** again after a minute. The
  conversion runs in its own process and is killed automatically after a
  timeout, so the dashboard itself never freezes.
- Registers already printed are not selected again when the same date is
  rebuilt; you can still tick them and print again deliberately.
- Signage (one per room) is planned for a later version.
