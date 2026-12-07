"""Silent PDF printing through SumatraPDF."""
from __future__ import annotations

import os
import subprocess

from .config import ROOT, get_orientation

_CREATE_NO_WINDOW = 0x08000000
_CACHE = {"at": 0.0, "printers": []}
_CACHE_TTL = 60.0


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_CREATE_NO_WINDOW,
    )


def list_printers(max_age: float = _CACHE_TTL) -> list[str]:
    import time

    now = time.time()
    if _CACHE["printers"] and now - _CACHE["at"] < max_age:
        return list(_CACHE["printers"])
    try:
        proc = _run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-Printer | Select-Object -ExpandProperty Name",
            ]
        )
        printers = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        if printers:
            _CACHE["printers"] = printers
            _CACHE["at"] = now
        return printers
    except Exception:
        return list(_CACHE["printers"])


def printer_exists(name: str) -> bool:
    if not name:
        return False
    return any(name.casefold() == p.casefold() for p in list_printers())


def build_settings(cfg: dict, duplex: str) -> str:
    printing = cfg["printing"]
    # Paper size, orientation and sides must be preset in the printer defaults
    # (Konica drivers ignore them per job). Sumatra's own "landscape" option
    # only rotates the page contents, so it must never be passed here.
    parts = [
        f"paper={printing.get('paper', 'A4')}",
        "fit",
        "duplexlong" if duplex == "duplexlong" else "simplex",
    ]
    return ",".join(parts)


def set_default_duplex(
    cfg: dict, mode: str, orientation: str | None = None
) -> tuple[bool, str]:
    """Change the printer's saved Print Type (its driver ignores per-job duplex)."""
    printing = cfg["printing"]
    printer = printing.get("printer", "")
    if not printer:
        return False, "No printer configured."
    orientation = orientation or get_orientation(cfg)
    if orientation not in ("landscape", "portrait"):
        return False, "Orientation must be landscape or portrait."
    script = ROOT / "tools" / "printer_duplex.ps1"
    if not script.exists():
        return False, "printer_duplex.ps1 is missing."
    try:
        proc = _run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                "-Printer",
                printer,
                "-Mode",
                mode,
                "-Paper",
                printing.get("paper", "A4"),
                "-Orientation",
                orientation,
            ],
            timeout=60,
        )
    except Exception as exc:
        return False, str(exc)
    if proc.returncode != 0 or "ok" not in (proc.stdout or "").lower():
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, detail or f"Could not set {mode}."
    return True, "ok"


def print_pdf(cfg: dict, pdf_path: str, duplex: str = "simplex", timeout: int = 180):
    """Print one PDF. Returns (ok: bool, message: str)."""
    sumatra = cfg["printing"].get("sumatra", "")
    printer = cfg["printing"].get("printer", "")
    if not sumatra or not os.path.exists(sumatra):
        return False, f"SumatraPDF not found at {sumatra}"
    if not os.path.exists(pdf_path):
        return False, f"PDF not found: {pdf_path}"
    if not printer:
        return False, "No printer configured."

    settings = build_settings(cfg, duplex)
    cmd = [
        sumatra,
        "-print-to",
        printer,
        "-print-settings",
        settings,
        "-silent",
        pdf_path,
    ]
    try:
        proc = _run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "Printing timed out."
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        return False, detail or f"SumatraPDF exited with code {proc.returncode}"
    return True, f"Sent to {printer} ({settings})"
