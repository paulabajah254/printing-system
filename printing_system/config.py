"""Configuration loading for the printing system."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
_ORIENTATION_LOCK = threading.Lock()


def get_orientation(cfg: dict) -> str:
    """Return the configured paper orientation, defaulting to landscape."""
    printing = cfg.get("printing", {})
    value = str(printing.get("orientation", "")).strip().lower()
    if value in ("landscape", "portrait"):
        return value
    # Backwards compatibility with the old boolean setting.
    return "landscape" if printing.get("landscape", True) else "portrait"


def _replace_orientation_line(path: Path, orientation: str) -> None:
    """Update only the orientation line so comments and layout survive."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    printing_index = None
    in_printing = False
    replaced = False

    for index, line in enumerate(lines):
        stripped = line.strip()
        if re.match(r"^printing:\s*(?:#.*)?$", line):
            printing_index = index
            in_printing = True
            continue
        if not in_printing:
            continue
        if stripped and not line[0].isspace() and not stripped.startswith("#"):
            in_printing = False
            continue
        match = re.match(r"^(\s+)(?:orientation|landscape)(\s*:\s*).*?(\s+#.*)?$", line)
        if match:
            comment = match.group(3) or ""
            lines[index] = f"{match.group(1)}orientation: {orientation}{comment}"
            replaced = True
            break

    if not replaced:
        if printing_index is None:
            raise RuntimeError("Could not find the printing section in config.yaml.")
        lines.insert(printing_index + 1, f"  orientation: {orientation}")

    trailing = "\n" if text.endswith(("\n", "\r")) else ""
    path.write_text("\n".join(lines) + trailing, encoding="utf-8")


def set_orientation(cfg: dict, orientation: str) -> str:
    """Validate, save and apply a new orientation without restarting the app."""
    value = str(orientation or "").strip().lower()
    if value not in ("landscape", "portrait"):
        raise ValueError("Orientation must be landscape or portrait.")
    with _ORIENTATION_LOCK:
        path = Path(cfg.get("_config_path") or ROOT / "config.yaml")
        _replace_orientation_line(path, value)
        printing = cfg.setdefault("printing", {})
        printing["orientation"] = value
        # Keep the legacy key in sync for any external code still reading it.
        printing["landscape"] = value == "landscape"
    return value


def expand_path(value: str) -> str:
    """Expand %ENV%, ~ and make relative paths absolute from the project root."""
    if value is None:
        return None
    raw = os.path.expandvars(os.path.expanduser(str(value)))
    p = Path(raw)
    if not p.is_absolute():
        p = ROOT / p
    return str(p.resolve())


def load_config(config_path: str | None = None) -> dict:
    path = Path(config_path) if config_path else ROOT / "config.yaml"
    with open(path, "r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}

    cfg.setdefault("app", {})
    cfg.setdefault("paths", {})
    cfg.setdefault("source", {})
    cfg.setdefault("schedule", {})
    cfg.setdefault("printing", {})
    cfg.setdefault("register", {})

    cfg["_root"] = str(ROOT)
    cfg["_config_path"] = str(path)

    for key, value in list(cfg["paths"].items()):
        cfg["paths"][key] = expand_path(value)

    cfg["source"]["watch_dirs"] = [expand_path(d) for d in cfg["source"].get("watch_dirs", [])]
    cfg["source"]["extensions"] = [e.lower() for e in cfg["source"].get("extensions", [".xlsx"])]
    cfg["printing"]["sumatra"] = expand_path(cfg["printing"].get("sumatra", ""))

    # Ensure writable folders exist.
    for key in ("output_dir", "inbox_dir", "log_dir"):
        p = cfg["paths"].get(key)
        if p:
            os.makedirs(p, exist_ok=True)
    db_dir = os.path.dirname(cfg["paths"]["db"])
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    return cfg
