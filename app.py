"""Entry point for the Registration Printing dashboard.

Run:  python app.py
Then open http://localhost:8756
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path

from printing_system.config import load_config
from printing_system.db import Ledger
from printing_system.service import Service
from printing_system.webapp import create_app


def setup_logging(cfg: dict) -> None:
    log_dir = Path(cfg["paths"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)

    level = getattr(logging, str(cfg["app"].get("log_level", "INFO")).upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s  %(name)s  %(message)s", "%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        log_dir / "printing.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)


def ensure_single_instance() -> bool:
    """Best-effort guard so two copies never print twice."""
    lock_path = Path(os.getenv("LOCALAPPDATA", ".")) / "PrintingSystem.lock"
    try:
        import msvcrt

        handle = open(lock_path, "w")
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        ensure_single_instance._handle = handle  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


def main() -> int:
    cfg = load_config()
    setup_logging(cfg)
    log = logging.getLogger("printing.app")

    if not ensure_single_instance():
        log.error("Another copy of the printing system is already running (port %s).", cfg["app"]["port"])
        print("\nThe printing system is already running.")
        print(f"Open http://localhost:{cfg['app']['port']} in your browser.\n")
        return 1

    ledger = Ledger(cfg["paths"]["db"])
    service = Service(cfg, ledger)

    worker = threading.Thread(target=service.run_background, name="watcher", daemon=True)
    worker.start()

    app = create_app(cfg, ledger, service)

    host = cfg["app"].get("host", "127.0.0.1")
    port = int(cfg["app"].get("port", 8756))
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"

    if cfg["app"].get("open_browser", True):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    log.info("Dashboard starting at %s", url)
    print(f"\n  Registration Printing  ->  {url}\n  Press Ctrl+C to stop.\n")

    try:
        app.run(host=host, port=port, debug=False, use_reloader=False, threaded=True)
    except KeyboardInterrupt:
        log.info("Stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
