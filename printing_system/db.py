"""Small SQLite persistence layer: batches, items and processed files."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_date TEXT NOT NULL,
    source_file TEXT,
    source_hash TEXT,
    created_at TEXT NOT NULL,
    printed_at TEXT,
    status TEXT NOT NULL DEFAULT 'prepared',
    orientation TEXT NOT NULL DEFAULT 'landscape'
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    pages INTEGER NOT NULL DEFAULT 0,
    pdf_path TEXT NOT NULL,
    included INTEGER NOT NULL DEFAULT 1,
    printed INTEGER NOT NULL DEFAULT 0,
    printed_at TEXT,
    previously_printed INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (batch_id) REFERENCES batches(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS processed_files (
    hash TEXT PRIMARY KEY,
    path TEXT,
    processed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_runs (
    run_date TEXT PRIMARY KEY,
    ran_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_batch ON items(batch_id);
CREATE INDEX IF NOT EXISTS idx_batches_date ON batches(target_date);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Ledger:
    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.path = db_path
        with self._conn() as conn:
            conn.executescript(SCHEMA)
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(batches)").fetchall()
            }
            if "orientation" not in columns:
                conn.execute(
                    "ALTER TABLE batches ADD COLUMN orientation TEXT NOT NULL DEFAULT 'landscape'"
                )

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    # ---------------------------------------------------------------- files
    def file_seen(self, file_hash: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_files WHERE hash = ?", (file_hash,)
            ).fetchone()
        return row is not None

    def mark_file(self, file_hash: str, path: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO processed_files (hash, path, processed_at) VALUES (?,?,?)",
                (file_hash, path, _now()),
            )

    # --------------------------------------------------------------- daily
    def daily_done(self, run_date: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM daily_runs WHERE run_date = ?", (run_date,)
            ).fetchone()
        return row is not None

    def mark_daily(self, run_date: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO daily_runs (run_date, ran_at) VALUES (?,?)",
                (run_date, _now()),
            )

    # ------------------------------------------------------------- batches
    def create_batch(
        self, target_date: str, source_file: str, source_hash: str,
        orientation: str = "landscape",
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO batches (target_date, source_file, source_hash, created_at, status, orientation)"
                " VALUES (?,?,?,?,'preparing',?)",
                (target_date, source_file, source_hash, _now(), orientation),
            )
            return int(cur.lastrowid)

    def finish_batch(self, batch_id: int, status: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE batches SET status = ? WHERE id = ?", (status, batch_id))

    def add_item(
        self,
        batch_id: int,
        company: str,
        title: str,
        rows: int,
        pages: int,
        pdf_path: str,
        previously_printed: bool,
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO items (batch_id, company, title, rows, pages, pdf_path,"
                " included, printed, previously_printed) VALUES (?,?,?,?,?,?,?,?,?)",
                (batch_id, company, title, rows, pages, pdf_path,
                 0 if previously_printed else 1, 0, 1 if previously_printed else 0),
            )
            return int(cur.lastrowid)

    def get_batch(self, batch_id: int) -> dict | None:
        with self._conn() as conn:
            b = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
            if not b:
                return None
            items = conn.execute(
                "SELECT * FROM items WHERE batch_id = ? ORDER BY id", (batch_id,)
            ).fetchall()
        return {"batch": dict(b), "items": [dict(i) for i in items]}

    def get_item(self, item_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def set_included(self, item_id: int, included: int) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE items SET included = ? WHERE id = ?", (included, item_id))

    def latest_batch(self, target_date: str) -> dict | None:
        with self._conn() as conn:
            b = conn.execute(
                "SELECT * FROM batches WHERE target_date = ? ORDER BY id DESC LIMIT 1",
                (target_date,),
            ).fetchone()
        if not b:
            return None
        return self.get_batch(int(b["id"]))

    def history(self, limit: int = 12) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT b.*, (SELECT COUNT(*) FROM items i WHERE i.batch_id=b.id) AS item_count,"
                " (SELECT SUM(i.pages) FROM items i WHERE i.batch_id=b.id) AS total_pages,"
                " (SELECT SUM(i.printed) FROM items i WHERE i.batch_id=b.id) AS printed_count"
                " FROM batches b ORDER BY b.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def was_printed_before(self, target_date: str, company: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM items i JOIN batches b ON i.batch_id = b.id"
                " WHERE b.target_date = ? AND i.company = ? AND i.printed = 1 LIMIT 1",
                (target_date, company),
            ).fetchone()
        return row is not None

    def mark_item_printed(self, item_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE items SET printed = 1, printed_at = ? WHERE id = ?",
                (_now(), item_id),
            )

    def batch_fully_printed(self, batch_id: int) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS remaining FROM items WHERE batch_id = ? AND printed = 0",
                (batch_id,),
            ).fetchone()
            total = conn.execute(
                "SELECT COUNT(*) AS total FROM items WHERE batch_id = ?", (batch_id,)
            ).fetchone()
        return row["remaining"] == 0 and total["total"] > 0

    def mark_batch_printed(self, batch_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE batches SET printed_at = ?, status = 'printed' WHERE id = ?",
                (_now(), batch_id),
            )
