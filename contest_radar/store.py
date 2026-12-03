from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .models import Contest
from .timeutil import now_utc, parse_iso, to_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS contests (
    cid TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    data TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    enrich_hash TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    duplicate_of TEXT,
    notified_new TEXT,
    status TEXT NOT NULL DEFAULT 'new'
);
CREATE INDEX IF NOT EXISTS idx_contests_platform ON contests(platform);
CREATE TABLE IF NOT EXISTS reminders (
    cid TEXT NOT NULL,
    hours INTEGER NOT NULL,
    deadline TEXT NOT NULL,
    sent_at TEXT NOT NULL,
    PRIMARY KEY (cid, hours, deadline)
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cid TEXT NOT NULL,
    action TEXT NOT NULL,
    source TEXT NOT NULL,
    ref TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(source, ref)
);
CREATE TABLE IF NOT EXISTS prefs (
    feature TEXT PRIMARY KEY,
    weight REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    report TEXT NOT NULL
);
"""

FEEDBACK_STATUS = {"like": "liked", "ignore": "ignored", "joined": "joined"}


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL" if str(path) != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # ---- contests -------------------------------------------------------
    def get(self, cid: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM contests WHERE cid=?", (cid,)).fetchone()

    def contest(self, cid: str) -> Contest | None:
        row = self.get(cid)
        return Contest.from_dict(json.loads(row["data"])) if row else None

    def known_ids(self) -> set[str]:
        return {r[0] for r in self.db.execute("SELECT cid FROM contests")}

    def save(self, c: Contest, *, enriched: bool = False, now: datetime | None = None) -> None:
        ts = to_iso(now or now_utc())
        data = json.dumps(c.to_dict(), ensure_ascii=False)
        h = c.content_hash()
        row = self.get(c.cid)
        if row is None:
            self.db.execute(
                "INSERT INTO contests(cid, platform, data, content_hash, enrich_hash, first_seen, last_seen)"
                " VALUES (?,?,?,?,?,?,?)", (c.cid, c.platform, data, h, h if enriched else None, ts, ts))
        else:
            self.db.execute(
                "UPDATE contests SET data=?, content_hash=?, last_seen=?,"
                " enrich_hash=COALESCE(?, enrich_hash) WHERE cid=?",
                (data, h, ts, h if enriched else None, c.cid))

    def needs_enrich(self, c: Contest) -> bool:
        row = self.get(c.cid)
        return row is None or row["enrich_hash"] != c.content_hash()

    def stored_enrichment(self, cid: str) -> dict | None:
        row = self.get(cid)
        if not row or not row["enrich_hash"]:
            return None
        d = json.loads(row["data"])
        return {k: d.get(k) for k in ("categories", "gpu", "difficulty", "data_scale", "summary", "data_bytes")}

    def set_duplicate(self, cid: str, of: str | None) -> None:
        self.db.execute("UPDATE contests SET duplicate_of=? WHERE cid=?", (of, cid))

    def mark_notified(self, cids: list[str], now: datetime | None = None) -> None:
        ts = to_iso(now or now_utc())
        self.db.executemany("UPDATE contests SET notified_new=? WHERE cid=?", [(ts, c) for c in cids])

    def active(self, now: datetime | None = None, include_duplicates: bool = False) -> list[tuple[Contest, sqlite3.Row]]:
        now = now or now_utc()
        sql = "SELECT * FROM contests" + ("" if include_duplicates else " WHERE duplicate_of IS NULL")
        out = []
        for row in self.db.execute(sql):
            c = Contest.from_dict(json.loads(row["data"]))
            if c.end is None or c.end >= now:
                out.append((c, row))
        return out

    def set_status(self, cid: str, status: str) -> None:
        self.db.execute("UPDATE contests SET status=? WHERE cid=?", (status, cid))

    # ---- reminders ------------------------------------------------------
    def reminder_sent(self, cid: str, hours: int, deadline: datetime) -> bool:
        return self.db.execute("SELECT 1 FROM reminders WHERE cid=? AND hours=? AND deadline=?",
                               (cid, hours, to_iso(deadline))).fetchone() is not None

    def mark_reminder(self, cid: str, hours: int, deadline: datetime, now: datetime | None = None) -> None:
        self.db.execute("INSERT OR IGNORE INTO reminders VALUES (?,?,?,?)",
                        (cid, hours, to_iso(deadline), to_iso(now or now_utc())))

    # ---- feedback -------------------------------------------------------
    def add_feedback(self, cid: str, action: str, source: str, ref: str | None = None,
                     now: datetime | None = None) -> bool:
        """Returns False when this (source, ref) was already recorded."""
        try:
            self.db.execute("INSERT INTO feedback(cid, action, source, ref, created_at) VALUES (?,?,?,?,?)",
                            (cid, action, source, ref, to_iso(now or now_utc())))
        except sqlite3.IntegrityError:
            return False
        if action in FEEDBACK_STATUS:
            self.set_status(cid, FEEDBACK_STATUS[action])
        return True

    def feedback_history(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM feedback ORDER BY id").fetchall()

    # ---- prefs / meta / runs -------------------------------------------
    def prefs(self) -> dict[str, float]:
        return {r["feature"]: r["weight"] for r in self.db.execute("SELECT * FROM prefs")}

    def set_prefs(self, prefs: dict[str, float]) -> None:
        self.db.execute("DELETE FROM prefs")
        self.db.executemany("INSERT INTO prefs VALUES (?,?)", list(prefs.items()))

    def meta(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT INTO meta VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (key, value))

    def meta_time(self, key: str) -> datetime | None:
        return parse_iso(self.meta(key))

    def log_run(self, report: dict, now: datetime | None = None) -> None:
        self.db.execute("INSERT INTO runs(started_at, report) VALUES (?,?)",
                        (to_iso(now or now_utc()), json.dumps(report, ensure_ascii=False)))
        self.db.execute("DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 500)")

    def commit(self) -> None:
        self.db.commit()
