from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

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
            CREATE TABLE IF NOT EXISTS research_tasks (
                id TEXT PRIMARY KEY, created REAL NOT NULL, status TEXT NOT NULL, data TEXT NOT NULL
            );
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
        self.db.execute("DELETE FROM research_tasks WHERE created < ?", (cutoff,))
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
        sql = "SELECT uid, kind, source, author, text, url, published, fetched, extra FROM items WHERE 1=1"
        args: list = []
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += kinds
        if q:
            sql += " AND (text LIKE ? OR source LIKE ? OR author LIKE ?)"
            args += [f"%{q}%"] * 3
        if before:
            sql += " AND published < ?"
            args.append(before)
        sql += " ORDER BY published DESC LIMIT ?"
        args.append(limit)
        rows = self.db.execute(sql, args).fetchall()
        return [
            {"uid": r[0], "kind": r[1], "source": r[2], "author": r[3], "text": r[4], "url": r[5],
             "published": r[6], "fetched": r[7], **json.loads(r[8] or "{}")}
            for r in rows
        ]

    def get_item(self, uid: str) -> dict | None:
        r = self.db.execute("SELECT uid, kind, source, author, text, url, published, extra FROM items WHERE uid=?",
                            (uid,)).fetchone()
        if not r:
            return None
        return {"uid": r[0], "kind": r[1], "source": r[2], "author": r[3], "text": r[4], "url": r[5],
                "published": r[6], **json.loads(r[7] or "{}")}

    def count_items_since(self, ts: float) -> dict[str, int]:
        rows = self.db.execute("SELECT kind, COUNT(*) FROM items WHERE published >= ? GROUP BY kind", (ts,)).fetchall()
        return {k: n for k, n in rows}

    def count_ai_since(self, ts: float, min_score: int = 6) -> int:
        """Stored analyses only. Analysis stays off, so this is zero unless rows already exist."""
        row = self.db.execute(
            "SELECT COUNT(*) FROM analyses WHERE ts >= ? AND score >= ?", (ts, min_score)
        ).fetchone()
        return int(row[0] or 0)

    # -- AI 研究员 ---------------------------------------------------------------
    def search_related(self, terms: list[str], around: float, window: float, exclude: str = "",
                       limit: int = 10) -> list[dict]:
        """找和触发消息相关的消息：时间在 ±window 内，按命中的检索词个数排序。"""
        if not terms:
            return []
        like = " OR ".join(["text LIKE ?"] * len(terms))
        rows = self.db.execute(
            f"SELECT uid, kind, source, author, text, url, published FROM items"
            f" WHERE published BETWEEN ? AND ? AND uid != ? AND ({like}) ORDER BY published DESC LIMIT 200",
            [around - window, around + window, exclude, *[f"%{t}%" for t in terms]],
        ).fetchall()
        out = []
        for r in rows:
            low = (r[4] or "").lower()
            hits = [t for t in terms if t.lower() in low]
            out.append({"uid": r[0], "kind": r[1], "source": r[2], "author": r[3], "text": r[4], "url": r[5],
                        "published": r[6], "hits": hits})
        out.sort(key=lambda x: (len(x["hits"]), x["published"]), reverse=True)
        return out[:limit]

    def save_research_task(self, tid: str, created: float, status: str, data: str) -> None:
        self.db.execute(
            "INSERT INTO research_tasks(id, created, status, data) VALUES(?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET status=excluded.status, data=excluded.data",
            (tid, created, status, data),
        )
        self.db.commit()

    def load_research_tasks(self, limit: int = 200) -> list[dict]:
        rows = self.db.execute("SELECT data FROM research_tasks ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows][::-1]
