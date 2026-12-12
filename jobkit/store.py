"""SQLite ledger with a locked write path, plus the table repost detection reads.

The CSV ledger (ledger.py) stays the default and the format you edit by hand. Point
`ledger_path` at a `.sqlite` file (or run `jobkit ledger import`) when more than one process
writes: a scheduled scan and you adding a row at the same time.

Locking: every write runs inside `Store.write()`, which opens `BEGIN IMMEDIATE`. SQLite then
holds one writer at a time; another writer waits up to `timeout` seconds (`busy_timeout`)
instead of failing or interleaving. WAL mode lets readers keep reading during a write.
"""
from __future__ import annotations

import csv
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .ledger import COLUMNS, Record, parse_date, record_from_row

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    date_applied  TEXT NOT NULL,
    company       TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT '',
    track         TEXT NOT NULL DEFAULT '',
    channel       TEXT NOT NULL DEFAULT '',
    outcome       TEXT NOT NULL DEFAULT 'applied',
    stage         TEXT NOT NULL DEFAULT '',
    notes         TEXT NOT NULL DEFAULT '',
    rejected_date TEXT NOT NULL DEFAULT '',
    url           TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS postings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    company    TEXT NOT NULL,
    title      TEXT NOT NULL,
    city       TEXT NOT NULL DEFAULT '',
    first_seen TEXT NOT NULL,
    root_seen  TEXT NOT NULL,
    url        TEXT NOT NULL DEFAULT '',
    shingles   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS postings_company ON postings(company);
"""


class Store:
    def __init__(self, path: str | Path, timeout: float = 30.0):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: we issue BEGIN IMMEDIATE ourselves in write().
        self.db = sqlite3.connect(str(self.path), timeout=timeout, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
        self.db.execute("PRAGMA journal_mode = WAL")
        with self.write():
            for stmt in SCHEMA.split(";"):
                if stmt.strip():
                    self.db.execute(stmt)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.db.close()

    @contextmanager
    def write(self):
        """The only way this module writes: one writer at a time, all-or-nothing."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")

    # --- applications -------------------------------------------------------------------------
    def records(self) -> list[Record]:
        rows = self.db.execute("SELECT * FROM applications ORDER BY id").fetchall()
        return [record_from_row(dict(r)) for r in rows if (r["company"] or "").strip()]

    def add(self, company: str, role: str = "", date_applied: str = "", outcome: str = "applied",
            **extra) -> int:
        if not company.strip():
            raise ValueError("company is required")
        if not parse_date(date_applied):
            raise ValueError(f"date_applied {date_applied!r} is not YYYY-MM-DD")
        cols = {"date_applied": date_applied, "company": company, "role": role, "outcome": outcome}
        cols.update({k: v for k, v in extra.items() if k in COLUMNS and k != "id"})
        with self.write() as db:
            cur = db.execute(f"INSERT INTO applications ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             list(cols.values()))
            return cur.lastrowid

    def update(self, app_id: int, **fields) -> None:
        fields = {k: v for k, v in fields.items() if k in COLUMNS and k != "id"}
        if not fields:
            return
        with self.write() as db:
            cur = db.execute(f"UPDATE applications SET {', '.join(k + '=?' for k in fields)} WHERE id=?",
                             [*fields.values(), app_id])
            if cur.rowcount != 1:
                raise KeyError(f"no application with id {app_id}")

    def import_csv(self, csv_path: str | Path) -> int:
        """Append every row of a CSV ledger; ids are reassigned by SQLite. Returns the row count."""
        text = Path(csv_path).read_text(encoding="utf-8", errors="replace")
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        n = 0
        with self.write() as db:
            for raw in csv.DictReader(lines):
                row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items() if k}
                if not row.get("company"):
                    continue
                cols = {k: row.get(k, "") for k in COLUMNS if k != "id" and k in row}
                db.execute(f"INSERT INTO applications ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                           list(cols.values()))
                n += 1
        return n

    def export_csv(self, csv_path: str | Path) -> int:
        rows = self.db.execute(f"SELECT {','.join(COLUMNS)} FROM applications ORDER BY id").fetchall()
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(COLUMNS)
            w.writerows([tuple(r) for r in rows])
        return len(rows)
