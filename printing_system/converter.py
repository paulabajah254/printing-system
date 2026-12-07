"""Word -> PDF conversion, isolated in its own process.

Word automation occasionally blocks on an invisible dialog. Running it in a
separate process lets the dashboard kill it safely after a timeout instead of
freezing the whole app.

Usage (worker):  python -m printing_system.converter <in_dir> <out_dir>
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from .config import ROOT

PDF_FORMAT = 17  # wdFormatPDF
_CREATE_NO_WINDOW = 0x08000000


def _word_pids() -> set[int]:
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq WINWORD.EXE", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=_CREATE_NO_WINDOW,
        )
        pids: set[int] = set()
        for line in proc.stdout.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].upper().startswith("WINWORD"):
                try:
                    pids.add(int(parts[1]))
                except ValueError:
                    continue
        return pids
    except Exception:
        return set()


def _kill(pids: set[int]) -> None:
    for pid in pids:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                timeout=20,
                creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass


def _worker(in_dir: str, out_dir: str) -> int:
    """Convert every .docx in in_dir. Prints JSON lines describing progress."""
    import comtypes.client

    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(
        p.resolve() for p in Path(in_dir).resolve().glob("*.docx") if not p.name.startswith("~$")
    )
    print(json.dumps({"event": "start", "files": len(files)}), flush=True)

    import time as _time

    before = _word_pids()
    owned: set[int] = set()
    word = None
    try:
        word = comtypes.client.CreateObject("Word.Application")
        owned = _word_pids() - before
        if owned:
            # We started this Word instance, so we may hide it and quit it.
            try:
                word.Visible = False
            except Exception:
                pass
            try:
                word.DisplayAlerts = 0
            except Exception:
                pass
        try:
            word.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
        except Exception:
            pass

        for docx in files:
            pdf = out / (docx.stem + ".pdf")
            try:
                if pdf.exists():
                    pdf.unlink()
                doc = word.Documents.Open(str(docx), False, True, False)
                try:
                    doc.SaveAs2(str(pdf), PDF_FORMAT)
                finally:
                    doc.Close(False)
                if pdf.exists() and pdf.stat().st_size > 0:
                    print(json.dumps({"event": "ok", "name": docx.name}), flush=True)
                else:
                    print(json.dumps({"event": "error", "name": docx.name,
                                      "message": "PDF was not written"}), flush=True)
            except Exception as exc:
                print(json.dumps({"event": "error", "name": docx.name,
                                  "message": str(exc)}), flush=True)
    except Exception as exc:
        print(json.dumps({"event": "fatal", "message": str(exc)}), flush=True)
        return 2
    finally:
        if word is not None and owned:
            try:
                word.Quit()
            except Exception:
                pass
            try:
                del word
            except Exception:
                pass
        # Word sometimes lingers after Quit; only terminate the instance that
        # this worker created, never one the user already had open.
        for _ in range(10):
            alive = _word_pids() & owned
            if not alive:
                break
            _time.sleep(0.5)
        _kill(_word_pids() & owned)
        print(json.dumps({"event": "done"}), flush=True)
    return 0


def convert(in_dir: str, out_dir: str, timeout: int = 240) -> dict:
    """Run the worker with a hard timeout. Returns {ok, errors, raw, timed_out}.

    If Word is already open the worker attaches to that instance and leaves it
    running; only a Word instance started by the worker is shut down again.
    """
    in_dir = str(Path(in_dir).resolve())
    out_dir = str(Path(out_dir).resolve())
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "printing_system.converter", in_dir, out_dir]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
        output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        output = ((exc.stdout or "") if isinstance(exc.stdout, str) else "")
        timed_out = True
        left_behind = _word_pids() - before
        _kill(left_behind)

    ok: list[str] = []
    errors: list[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("event") == "ok":
            ok.append(msg.get("name", ""))
        elif msg.get("event") in ("error", "fatal"):
            name = msg.get("name")
            detail = msg.get("message", "conversion failed")
            errors.append(f"{name}: {detail}" if name else detail)

    if timed_out and not errors:
        errors.append("PDF conversion timed out. Close Word and try Regenerate.")

    return {"ok": ok, "errors": errors, "raw": output, "timed_out": timed_out}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: python -m printing_system.converter <in_dir> <out_dir>")
        raise SystemExit(2)
    raise SystemExit(_worker(sys.argv[1], sys.argv[2]))
