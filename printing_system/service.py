"""Orchestration: find the forecast, build registers, print, watch and schedule."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import forecast, printer, render
from .config import get_orientation
from .db import Ledger

log = logging.getLogger("printing.service")

_TEMP_SUFFIXES = (".crdownload", ".part", ".tmp", ".download")
_LOCK = threading.Lock()


def file_hash(path: str, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_candidate(path: Path, extensions: list[str]) -> bool:
    name = path.name
    if name.startswith("~$"):
        return False
    if path.suffix.lower() not in extensions:
        return False
    if name.lower().endswith(_TEMP_SUFFIXES):
        return False
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


class Service:
    def __init__(self, cfg: dict, ledger: Ledger):
        self.cfg = cfg
        self.ledger = ledger
        self._prepare_lock = threading.Lock()
        self._print_lock = threading.Lock()
        self.state = {
            "last_error": None,
            "last_prepare": None,
            "last_source": None,
            "last_watch": None,
            "watching": True,
            "preparing": False,
        }

    # ------------------------------------------------------------- helpers
    @staticmethod
    def tomorrow() -> date:
        return date.today() + timedelta(days=1)

    def candidate_files(self) -> list[Path]:
        extensions = self.cfg["source"].get("extensions", [".xlsx"])
        found: list[Path] = []
        for directory in self.cfg["source"].get("watch_dirs", []):
            folder = Path(directory)
            if not folder.is_dir():
                continue
            if folder.resolve() == (Path(self.cfg["paths"]["output_dir"])).resolve():
                continue
            try:
                for entry in folder.iterdir():
                    if _is_candidate(entry, extensions):
                        found.append(entry)
            except OSError:
                continue
        found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return found

    def resolve_source(self):
        """Return (path, hash, extracted) for the newest file that is a forecast."""
        stable_seconds = float(self.cfg["source"].get("stable_seconds", 3))
        now = time.time()
        for path in self.candidate_files():
            try:
                if now - path.stat().st_mtime < stable_seconds:
                    continue
                data = forecast.extract(str(path))
            except Exception as exc:  # unreadable / locked file
                log.debug("Skipping %s: %s", path, exc)
                continue
            if data["ok"]:
                return str(path), file_hash(str(path)), data
        return None

    def _copy_to_inbox(self, path: str, digest: str) -> str:
        inbox = Path(self.cfg["paths"]["inbox_dir"])
        inbox.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        target = inbox / f"{stamp}_{digest[:8]}_{Path(path).name}"
        if not target.exists():
            try:
                shutil.copy2(path, target)
            except OSError as exc:
                log.warning("Could not copy to inbox: %s", exc)
                return path
        return str(target)

    # ------------------------------------------------------------- prepare
    def prepare(self, target: date | str | None = None, source_path: str | None = None):
        self.state["preparing"] = True
        try:
            return self._prepare_impl(target, source_path)
        finally:
            self.state["preparing"] = False

    def _prepare_impl(self, target: date | str | None = None, source_path: str | None = None):
        if target is None:
            target = self.tomorrow()
        if isinstance(target, str):
            target = date.fromisoformat(target)
        target_iso = target.isoformat()

        with self._prepare_lock:
            if source_path:
                path, digest, data = source_path, file_hash(source_path), forecast.extract(source_path)
                if not data["ok"]:
                    raise RuntimeError(data["reason"])
            else:
                resolved = self.resolve_source()
                if not resolved:
                    raise RuntimeError("No Banquet Forecast spreadsheet found in the watched folders.")
                path, digest, data = resolved

            meetings, _ = forecast.meetings_for(path, target)
            archived = self._copy_to_inbox(path, digest)
            orientation = get_orientation(self.cfg)
            batch_id = self.ledger.create_batch(
                target_iso, archived, digest, orientation=orientation
            )

            if not meetings:
                self.ledger.finish_batch(batch_id, "empty")
                self.ledger.mark_file(digest, path)
                self.state["last_prepare"] = datetime.now().isoformat(timespec="seconds")
                self.state["last_error"] = None
                self.state["last_source"] = {
                    "path": archived, "name": Path(path).name, "hash": digest[:8]
                }
                return self.ledger.get_batch(batch_id)

            registers_dir = Path(self.cfg["paths"]["output_dir"]) / target_iso / "registers"
            work_dir = Path(self.cfg["paths"]["output_dir"]) / target_iso / "_work" / f"b{batch_id}"
            registers_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)
            for old in work_dir.glob("*.docx"):
                old.unlink(missing_ok=True)

            date_text = render.format_register_date(target)
            venue_line = self.cfg["register"].get("venue_line", "")
            suffix = self.cfg["register"].get("meeting_suffix", " MEETING")
            upper = bool(self.cfg["register"].get("company_upper", True))

            plan = []
            for index, meeting in enumerate(meetings, start=1):
                title = render.build_title(meeting["company"], suffix, upper)
                slug = render.slugify(meeting["company"])
                stem = f"b{batch_id}_{index:02d}_{slug}"
                docx_path = work_dir / f"{stem}.docx"
                render.build_register_docx(
                    self.cfg["paths"]["template"],
                    str(docx_path),
                    title=title,
                    date_text=date_text,
                    venue_line=venue_line,
                    rows=int(meeting["rows"]),
                    orientation=orientation,
                )
                plan.append(
                    {
                        "meeting": meeting,
                        "title": title,
                        "stem": stem,
                        "docx": str(docx_path),
                    }
                )

            conversion = render.word_to_pdf(str(work_dir), str(registers_dir))
            if conversion["errors"]:
                log.warning("Word conversion errors: %s", conversion["errors"])

            added = 0
            for entry in plan:
                pdf_path = registers_dir / f"{entry['stem']}.pdf"
                if not pdf_path.exists() or pdf_path.stat().st_size == 0:
                    log.error("Missing PDF for %s", entry["stem"])
                    continue
                pages = render.pdf_page_count(str(pdf_path))
                company = entry["meeting"]["company"]
                previously = self.ledger.was_printed_before(target_iso, company)
                self.ledger.add_item(
                    batch_id,
                    company=company,
                    title=entry["title"],
                    rows=int(entry["meeting"]["rows"]),
                    pages=pages,
                    pdf_path=str(pdf_path),
                    previously_printed=previously,
                )
                added += 1

            status = "prepared" if added else "failed"
            if conversion["errors"] and added:
                status = "partial"
            self.ledger.finish_batch(batch_id, status)
            self.ledger.mark_file(digest, path)
            self.state["last_prepare"] = datetime.now().isoformat(timespec="seconds")
            self.state["last_error"] = None
            self.state["last_source"] = {
                "path": archived, "name": Path(path).name, "hash": digest[:8]
            }
            return self.ledger.get_batch(batch_id)

    # --------------------------------------------------------------- print
    def print_selected(self, batch_id: int, item_ids: list[int], duplex: str = "simplex"):
        with self._print_lock:
            data = self.ledger.get_batch(int(batch_id))
            if not data:
                return {"ok": False, "error": "Batch not found."}
            orientation = data["batch"].get("orientation", "landscape")
            if orientation not in ("landscape", "portrait"):
                return {"ok": False, "error": "Batch has an invalid paper orientation."}
            if orientation != get_orientation(self.cfg):
                return {
                    "ok": False,
                    "error": "Orientation changed. Prepare the batch again before printing.",
                }
            configured = self.cfg["printing"].get("printer", "")
            if not printer.printer_exists(configured):
                return {
                    "ok": False,
                    "error": f'Printer "{configured}" is not available on this PC.',
                }
            wanted = set(int(i) for i in item_ids)
            items = [i for i in data["items"] if int(i["id"]) in wanted]
            if not items:
                return {"ok": False, "error": "No registers selected."}

            # The printer's driver ignores per-job paper/orientation/sides, so
            # the saved defaults must be set before the job is submitted.
            ok_mode, mode_message = printer.set_default_duplex(
                self.cfg, duplex, orientation=orientation
            )
            if not ok_mode:
                return {
                    "ok": False,
                    "error": f"Could not apply print settings: {mode_message}",
                }

            results = []
            for item in items:
                ok, message = printer.print_pdf(
                    self.cfg, item["pdf_path"], duplex=duplex
                )
                if ok:
                    self.ledger.mark_item_printed(int(item["id"]))
                results.append(
                    {
                        "id": item["id"],
                        "company": item["company"],
                        "ok": ok,
                        "message": message,
                    }
                )
            if self.ledger.batch_fully_printed(int(batch_id)):
                self.ledger.mark_batch_printed(int(batch_id))
            if duplex == "duplexlong":
                # Leave the shared printer on its everyday one-sided setting.
                printer.set_default_duplex(
                    self.cfg, "simplex", orientation=orientation
                )
            return {
                "ok": all(r["ok"] for r in results),
                "results": results,
            }

    # ------------------------------------------------------------ watch/sched
    def watch_tick(self):
        resolved = self.resolve_source()
        if not resolved:
            self.state["last_watch"] = "no-forecast"
            return None
        path, digest, _data = resolved
        self.state["last_watch"] = Path(path).name
        if self.ledger.file_seen(digest):
            return None
        try:
            log.info("New forecast detected: %s", path)
            return self.prepare(source_path=path)
        except Exception as exc:
            self.state["last_error"] = str(exc)
            log.exception("Auto-prepare failed: %s", exc)
            return None

    def schedule_tick(self):
        if not self.cfg["schedule"].get("enabled", True):
            return None
        now = datetime.now()
        threshold = str(self.cfg["schedule"].get("daily_prepare", "15:00"))
        today_iso = now.date().isoformat()
        if now.strftime("%H:%M") < threshold:
            return None
        if self.ledger.daily_done(today_iso):
            return None
        # Never duplicate a batch that was already prepared for tomorrow
        # (for example by the Downloads watcher or the Prepare button).
        if self.ledger.latest_batch(self.tomorrow().isoformat()):
            self.ledger.mark_daily(today_iso)
            return None
        try:
            log.info("Scheduled %s run", threshold)
            result = self.prepare()
            self.ledger.mark_daily(today_iso)
            return result
        except Exception as exc:
            self.state["last_error"] = str(exc)
            log.exception("Scheduled prepare failed: %s", exc)
            return None

    def run_background(self):
        poll = int(self.cfg["source"].get("poll_seconds", 20))
        first = True
        while True:
            try:
                built = self.watch_tick()
                if first and not self.ledger.latest_batch(self.tomorrow().isoformat()):
                    if not built:
                        self.prepare()
                self.schedule_tick()
            except Exception as exc:  # never let the worker die
                self.state["last_error"] = str(exc)
                log.exception("Background loop error: %s", exc)
            first = False
            time.sleep(max(5, poll))
