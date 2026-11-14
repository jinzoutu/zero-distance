from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .analysis_common import public_ai
from .models import Item


class Store:
    """SQLite: dedupe of seen items, small key/value state, and a log of AI analyses / alerts."""

    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen (uid TEXT PRIMARY KEY, ts REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS analyses (
                uid TEXT PRIMARY KEY, ts REAL NOT NULL, source TEXT, text TEXT, url TEXT,
                score INTEGER, alerted INTEGER, result TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_analyses_ts ON analyses(ts);
            CREATE TABLE IF NOT EXISTS items (
                uid TEXT PRIMARY KEY, kind TEXT NOT NULL, source TEXT, author TEXT, text TEXT, url TEXT,
                published REAL NOT NULL, fetched REAL NOT NULL, extra TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_items_published ON items(published);
            """
        )
        self.db.commit()

    # -- dedupe ---------------------------------------------------------------
    def is_seen(self, uid: str) -> bool:
        return self.db.execute("SELECT 1 FROM seen WHERE uid=?", (uid,)).fetchone() is not None

    def mark_seen(self, uid: str) -> bool:
        """Returns True if newly inserted (i.e. not seen before)."""
        cur = self.db.execute("INSERT OR IGNORE INTO seen(uid, ts) VALUES(?, ?)", (uid, time.time()))
        self.db.commit()
        return cur.rowcount == 1

    def prune(self, days: int = 14) -> None:
        cutoff = time.time() - days * 86400
        self.db.execute("DELETE FROM seen WHERE ts < ?", (cutoff,))
        self.db.execute("DELETE FROM analyses WHERE ts < ?", (cutoff,))
        self.db.execute("DELETE FROM items WHERE fetched < ?", (cutoff,))
        self.db.commit()

    # -- kv state (e.g. twitter since_id) ------------------------------------
    def get(self, k: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return row[0] if row else default

    def set(self, k: str, v: str) -> None:
        self.db.execute("INSERT INTO kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
        self.db.commit()

    # -- analyses -------------------------------------------------------------
    def log_analysis(self, uid: str, source: str, text: str, url: str, score: int, alerted: bool, result: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO analyses(uid, ts, source, text, url, score, alerted, result) VALUES(?,?,?,?,?,?,?,?)",
            (uid, time.time(), source, text[:2000], url, score, int(alerted), json.dumps(result, ensure_ascii=False)),
        )
        self.db.commit()

    def recent_alert_headlines(self, hours: float = 6, limit: int = 30) -> list[str]:
        """Short summaries of what was already alerted recently, so the AI can flag duplicate events."""
        cutoff = time.time() - hours * 3600
        rows = self.db.execute(
            "SELECT result FROM analyses WHERE alerted=1 AND ts > ? ORDER BY ts DESC LIMIT ?", (cutoff, limit)
        ).fetchall()
        out = []
        for (r,) in rows:
            try:
                out.append(json.loads(r).get("headline", ""))
            except Exception:
                pass
        return [h for h in out if h]

    # -- items (history for the web page) -------------------------------------
    def save_item(self, it: Item) -> None:
        extra = {k: v for k, v in it.extra.items() if k in ("note", "stats")}
        self.db.execute(
            "INSERT OR IGNORE INTO items(uid, kind, source, author, text, url, published, fetched, extra)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (it.uid, it.kind, it.source, it.author, it.text, it.url, it.published_at.timestamp(), time.time(),
             json.dumps(extra, ensure_ascii=False)),
        )
        self.db.commit()

    def query_items(self, kinds: list[str] | None = None, q: str = "", before: float | None = None,
                    limit: int = 50) -> list[dict]:
        sql = (
            "SELECT i.uid, i.kind, i.source, i.author, i.text, i.url, i.published, i.fetched, i.extra, a.result "
            "FROM items i LEFT JOIN analyses a ON a.uid = i.uid WHERE 1=1"
        )
        args: list = []
        if kinds:
            sql += f" AND i.kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        if q:
            sql += " AND (i.text LIKE ? OR i.source LIKE ? OR i.author LIKE ?)"
            args += [f"%{q}%"] * 3
        if before:
            sql += " AND i.published < ?"
            args.append(before)
        sql += " ORDER BY i.published DESC LIMIT ?"
        args.append(limit)
        rows = self.db.execute(sql, args).fetchall()
        out = []
        for r in rows:
            item = {
                "uid": r[0], "kind": r[1], "source": r[2], "author": r[3], "text": r[4], "url": r[5],
                "published": r[6], "fetched": r[7], **json.loads(r[8] or "{}"),
            }
            item["ai"] = _stored_ai(r[9])
            out.append(item)
        return out

    def count_items_since(self, ts: float) -> dict[str, int]:
        rows = self.db.execute("SELECT kind, COUNT(*) FROM items WHERE published >= ? GROUP BY kind", (ts,)).fetchall()
        return {k: n for k, n in rows}


def _stored_ai(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return public_ai(data)
