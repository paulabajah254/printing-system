"""Read the Banquet Forecast spreadsheet and turn it into next-day meetings.

The forecast is a set of weekly tabs. Inside each tab there are date blocks:

    <date only>
    COMPANY | ACCOUNT PERSON | CHARGES | TIME | STATUS | MEETING ROOM | NUMBER OF PAX | ...
    ...
    TOTAL | ...

We find the header row, map the columns by name, and collect every booking under
the date block that precedes it.
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from datetime import date, datetime, timedelta

try:
    from openpyxl import load_workbook
except Exception:  # pragma: no cover - openpyxl is a hard requirement
    load_workbook = None


_DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
)


def _as_date(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 20000 < float(value) < 80000:
        return (datetime(1899, 12, 30) + timedelta(days=float(value))).date()
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{5}(\.0+)?", text):
        return (datetime(1899, 12, 30) + timedelta(days=float(text))).date()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return re.sub(r"\s+", " ", str(value).strip())


def _to_int(value) -> int:
    if value is None or value == "":
        return 0
    try:
        return max(0, int(round(float(str(value).replace(",", "").strip()))))
    except (TypeError, ValueError):
        return 0


def _clean_room(value) -> str:
    text = _text(value)
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".")[0]
    return text


def _load_sheets(path: str):
    """Return [(sheet_name, [row tuples])] for .xlsx/.xlsm or .csv."""
    lower = path.lower()
    if lower.endswith(".csv"):
        rows = []
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            for row in csv.reader(fh):
                rows.append(tuple(row))
        return [(path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1], rows)]

    if load_workbook is None:
        raise RuntimeError("openpyxl is not installed")
    wb = load_workbook(path, read_only=True, data_only=True)
    sheets = []
    try:
        for ws in wb.worksheets:
            rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
            sheets.append((ws.title, rows))
    finally:
        wb.close()
    return sheets


def _find_header(rows):
    """Locate the header row and return (index, column map)."""
    for idx, row in enumerate(rows[:25]):
        cells = [str(c).strip().upper() if c is not None else "" for c in row]
        if not any("COMPANY" in c for c in cells):
            continue
        has_pax = any("PAX" in c for c in cells)
        has_room = any("ROOM" in c for c in cells)
        if not (has_pax or has_room):
            continue

        def find(*needles, exact=None):
            for i, c in enumerate(cells):
                if exact and c == exact:
                    return i
                if not exact and any(n in c for n in needles):
                    return i
            return None

        mapping = {
            "company": find("COMPANY"),
            "person": find("PERSON"),
            "charges": find("CHARGE"),
            "time": find("TIME"),
            "status": find("STATUS"),
            "room": find("ROOM"),
            "pax": find("PAX"),
        }
        if mapping["company"] is not None and (
            mapping["pax"] is not None or mapping["room"] is not None
        ):
            return idx, mapping
    return None, None


def _cell(row, idx):
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def extract(path: str) -> dict:
    """Parse the workbook into date -> list of bookings."""
    sheets = _load_sheets(path)
    dates: dict[str, list[dict]] = {}
    date_objects: dict[str, date] = {}
    header_found = False
    booking_count = 0

    for _sheet_name, rows in sheets:
        header_idx, cols = _find_header(rows)
        if cols is None:
            continue
        header_found = True
        current: date | None = None
        for row in rows[header_idx + 1:]:
            if not row:
                continue
            non_blank = [c for c in row if not _is_blank(c)]
            first_date = _as_date(_cell(row, 0))
            if first_date is not None and len(non_blank) <= 1:
                current = first_date
                continue
            if current is None:
                continue

            company = _text(_cell(row, cols["company"]))
            if not company or company.upper().startswith(("TOTAL", "GRAND TOTAL")):
                continue
            if _as_date(company) is not None:
                continue

            key = current.isoformat()
            date_objects[key] = current
            dates.setdefault(key, []).append(
                {
                    "company": company,
                    "person": _text(_cell(row, cols["person"])),
                    "time": _text(_cell(row, cols["time"])),
                    "status": _text(_cell(row, cols["status"])),
                    "room": _clean_room(_cell(row, cols["room"])),
                    "pax": _to_int(_cell(row, cols["pax"])),
                }
            )
            booking_count += 1

    ok = header_found and booking_count > 0
    reason = ""
    if not header_found:
        reason = "No forecast header row (COMPANY + PAX/ROOM) was found."
    elif booking_count == 0:
        reason = "The workbook has a header but no dated bookings."

    return {
        "ok": ok,
        "reason": reason,
        "sheets": [name for name, _ in sheets],
        "dates": dates,
        "date_objects": date_objects,
        "booking_count": booking_count,
    }


def _company_key(name: str) -> str:
    text = re.sub(r"\s+", " ", name.strip())
    text = re.sub(r"\s*-\s*", "-", text)
    return text.upper()


def group_meetings(bookings: list[dict]) -> list[dict]:
    """Aggregate bookings into one register per company."""
    groups: dict[str, dict] = {}
    names: dict[str, Counter] = {}
    for b in bookings:
        key = _company_key(b["company"])
        names.setdefault(key, Counter())[b["company"]] += 1
        g = groups.setdefault(
            key,
            {"company": b["company"], "pax": 0, "rooms": [], "statuses": set(), "times": set()},
        )
        g["pax"] += b["pax"]
        if b["room"]:
            g["rooms"].append(b["room"])
        if b["status"]:
            g["statuses"].add(b["status"])
        if b["time"]:
            g["times"].add(b["time"])

    result = []
    for key, g in groups.items():
        g["company"] = names[key].most_common(1)[0][0]
        # de-duplicate rooms, keep order
        seen = set()
        rooms = []
        for r in g["rooms"]:
            if r not in seen:
                seen.add(r)
                rooms.append(r)
        g["rooms"] = rooms
        g["statuses"] = sorted(g["statuses"])
        g["times"] = sorted(g["times"])
        g["rows"] = max(1, g["pax"])
        result.append(g)
    return sorted(result, key=lambda x: x["company"].upper())


def meetings_for(path: str, target: date) -> tuple[list[dict], dict]:
    data = extract(path)
    bookings = data["dates"].get(target.isoformat(), [])
    return group_meetings(bookings), data
