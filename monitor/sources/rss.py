from __future__ import annotations

import calendar
import hashlib
import html
import re
from datetime import datetime, timezone

import feedparser
import httpx

from ..models import Item
from ..store import Store
from .base import UA, Source

_TAG = re.compile(r"<[^>]+>")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", s or ""))).strip()


class RssFeed(Source):
    def __init__(self, http: httpx.AsyncClient, store: Store, name: str, url: str, interval: float, note: str = ""):
        super().__init__(http, store)
        self.name = f"rss:{name}"
        self.label = name
        self.url = url
        self.interval = interval
        self.note = note

    async def poll(self) -> list[Item]:
        r = await self.http.get(self.url, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
        r.raise_for_status()
        feed = feedparser.parse(r.content)
        items = []
        for e in feed.entries[:30]:
            link = e.get("link", "")
            key = e.get("id") or link or e.get("title", "")
            if not key:
                continue
            ts = e.get("published_parsed") or e.get("updated_parsed")
            published = (
                datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc) if ts else datetime.now(timezone.utc)
            )
            title = _clean(e.get("title", ""))
            summary = _clean(e.get("summary", ""))[:800]
            text = title if not summary or summary.startswith(title) else f"{title}\n{summary}"
            items.append(
                Item(
                    uid="rss:" + hashlib.sha1(key.encode()).hexdigest(),
                    kind="news",
                    source=self.label,
                    text=text,
                    url=link,
                    published_at=published,
                    extra={"note": self.note},
                )
            )
        return items
