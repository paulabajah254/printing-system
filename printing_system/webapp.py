"""Flask dashboard for preparing, previewing and printing registers."""
from __future__ import annotations

import logging
import math
import os
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file

from . import printer
from .config import get_orientation, set_orientation

log = logging.getLogger("printing.web")


def _parse_date(value: str | None) -> date:
    if value:
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return date.today() + timedelta(days=1)


def _summary(data: dict | None) -> dict | None:
    if not data:
        return None
    items = data["items"]
    return {
        "batch": data["batch"],
        "items": [
            {
                "id": i["id"],
                "company": i["company"],
                "title": i["title"],
                "rows": i["rows"],
                "pages": i["pages"],
                "printed": bool(i["printed"]),
                "previously_printed": bool(i["previously_printed"]),
                "included": bool(i["included"]),
                "pdf_url": f"/api/pdf/{i['id']}",
            }
            for i in items
        ],
        "totals": {
            "companies": len(items),
            "registrations": sum(i["rows"] for i in items),
            "pages": sum(i["pages"] for i in items),
            "printed": sum(1 for i in items if i["printed"]),
        },
    }


def _combined_preview(cfg: dict, ledger, batch_id: int) -> str | None:
    data = ledger.get_batch(batch_id)
    if not data:
        return None
    target = data["batch"]["target_date"]
    out_path = Path(cfg["paths"]["output_dir"]) / target / f"batch_{batch_id}_preview.pdf"
    if out_path.exists() and out_path.stat().st_size > 0:
        return str(out_path)
    from pypdf import PdfWriter

    writer = PdfWriter()
    for item in data["items"]:
        if item["pdf_path"] and os.path.exists(item["pdf_path"]):
            try:
                writer.append(item["pdf_path"])
            except Exception as exc:
                log.warning("Could not merge %s: %s", item["pdf_path"], exc)
    if not len(writer.pages):
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as fh:
        writer.write(fh)
    return str(out_path)


def create_app(cfg: dict, ledger, service) -> Flask:
    base = Path(__file__).resolve().parent / "web"
    app = Flask(
        __name__,
        template_folder=str(base / "templates"),
        static_folder=str(base / "static"),
    )

    @app.get("/")
    def index():
        return render_template(
            "dashboard.html",
            default_date=service.tomorrow().isoformat(),
            printer_name=cfg["printing"].get("printer", ""),
            daily_time=cfg["schedule"].get("daily_prepare", "15:00"),
        )

    @app.get("/api/state")
    def api_state():
        target = _parse_date(request.args.get("date"))
        data = ledger.latest_batch(target.isoformat())
        configured = cfg["printing"].get("printer", "")
        source = service.state.get("last_source")
        return jsonify(
            {
                "target_date": target.isoformat(),
                "batch": _summary(data),
                "orientation": get_orientation(cfg),
                "source": source,
                "printer": {
                    "configured": configured,
                    "available": printer.printer_exists(configured),
                    "printers": printer.list_printers(),
                },
                "schedule": {
                    "enabled": cfg["schedule"].get("enabled", True),
                    "time": cfg["schedule"].get("daily_prepare", "15:00"),
                },
                "service": {
                    "preparing": bool(service.state.get("preparing")),
                    "last_prepare": service.state.get("last_prepare"),
                    "last_error": service.state.get("last_error"),
                    "last_watch": service.state.get("last_watch"),
                },
                "history": ledger.history(10),
            }
        )

    @app.post("/api/settings")
    def api_settings():
        payload = request.get_json(silent=True) or {}
        if "orientation" not in payload:
            return jsonify({"ok": False, "error": "Missing orientation."}), 400
        try:
            orientation = set_orientation(cfg, payload["orientation"])
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except (OSError, RuntimeError) as exc:
            log.exception("Could not save printing orientation")
            return jsonify({"ok": False, "error": str(exc)}), 500
        return jsonify({"ok": True, "orientation": orientation})

    @app.post("/api/prepare")
    def api_prepare():
        payload = request.get_json(silent=True) or {}
        target = payload.get("date") or service.tomorrow().isoformat()
        try:
            data = service.prepare(target)
        except Exception as exc:
            log.exception("Prepare failed")
            return jsonify({"ok": False, "error": str(exc)}), 400
        return jsonify({"ok": True, "batch": _summary(data)})

    @app.get("/api/pdf/<int:item_id>")
    def api_pdf(item_id: int):
        item = ledger.get_item(item_id)
        if not item or not os.path.exists(item["pdf_path"]):
            abort(404)
        return send_file(item["pdf_path"], mimetype="application/pdf", conditional=True)

    @app.get("/api/preview/<int:batch_id>")
    def api_preview(batch_id: int):
        path = _combined_preview(cfg, ledger, batch_id)
        if not path:
            abort(404)
        return send_file(path, mimetype="application/pdf", conditional=True)

    @app.post("/api/print")
    def api_print():
        payload = request.get_json(silent=True) or {}
        batch_id = payload.get("batch_id")
        item_ids = payload.get("item_ids") or []
        duplex = payload.get("duplex", "simplex")
        if duplex not in ("simplex", "duplexlong"):
            duplex = "simplex"
        if not batch_id:
            return jsonify({"ok": False, "error": "Missing batch id."}), 400
        result = service.print_selected(int(batch_id), item_ids, duplex)
        return jsonify(result), (200 if result.get("ok") else 400)

    @app.post("/api/open-folder")
    def api_open_folder():
        payload = request.get_json(silent=True) or {}
        batch_id = payload.get("batch_id")
        data = ledger.get_batch(int(batch_id)) if batch_id else None
        if not data:
            return jsonify({"ok": False, "error": "Batch not found."}), 404
        target = data["batch"]["target_date"]
        folder = Path(cfg["paths"]["output_dir"]) / target / "registers"
        if not folder.exists():
            return jsonify({"ok": False, "error": "Folder not found."}), 404
        os.startfile(str(folder))  # noqa: S606
        return jsonify({"ok": True})

    @app.post("/api/select")
    def api_select():
        payload = request.get_json(silent=True) or {}
        item_id = payload.get("item_id")
        included = 1 if payload.get("included") else 0
        if item_id is None:
            return jsonify({"ok": False}), 400
        ledger.set_included(int(item_id), included)
        return jsonify({"ok": True})

    return app
