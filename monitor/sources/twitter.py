"""Tweets via twitterapi.io advanced search (pay-per-use, https://docs.twitterapi.io).

Accounts are grouped into a few OR-queries ("from:a OR from:b ...") and polled with since_id,
so each poll only returns tweets we have not seen yet.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import httpx

from ..models import Item
from ..store import Store
from .base import Source, SourceError

log = logging.getLogger(__name__)

API = "https://api.twitterapi.io/twitter/tweet/advanced_search"


def _parse_time(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y")
    except Exception:
        return datetime.now(timezone.utc)


class TwitterSearch(Source):
    def __init__(
        self,
        http: httpx.AsyncClient,
        store: Store,
        api_key: str,
        name: str,
        query: str,
        interval: float,
        notes: dict[str, str] | None = None,
        max_pages: int = 3,
    ):
        super().__init__(http, store)
        self.api_key = api_key
        self.name = name
        self.query = query
        self.interval = interval
        self.notes = {k.lower(): v for k, v in (notes or {}).items()}
        self.max_pages = max_pages

    async def _get(self, query: str, cursor: str) -> dict:
        r = await self.http.get(
            API,
            params={"query": query, "queryType": "Latest", "cursor": cursor},
            headers={"X-API-Key": self.api_key},
            timeout=20,
        )
        if r.status_code == 402:
            raise SourceError("twitterapi.io 余额不足 (402)，请到 dashboard 充值", backoff=1800)
        if r.status_code == 429:
            raise SourceError("twitterapi.io 限流 (429)", backoff=30)
        if r.status_code == 401:
            raise SourceError("twitterapi.io API key 无效 (401)", backoff=3600)
        r.raise_for_status()
        return r.json()

    def _to_item(self, t: dict) -> Item:
        author = (t.get("author") or {}).get("userName", "")
        text = t.get("text", "")
        rt = t.get("retweeted_tweet")
        if rt:
            rt_author = (rt.get("author") or {}).get("userName", "")
            text = f"转推 @{rt_author}: {rt.get('text', '')}"
        qt = t.get("quoted_tweet")
        if qt:
            qt_author = (qt.get("author") or {}).get("userName", "")
            text += f"\n\n[引用 @{qt_author}]: {qt.get('text', '')}"
        followers = (t.get("author") or {}).get("followers")
        stats = f"赞{t.get('likeCount', 0)} 转{t.get('retweetCount', 0)} 浏览{t.get('viewCount', 0)}"
        if followers:
            stats += f" 作者粉丝{followers}"
        return Item(
            uid=f"tw:{t['id']}",
            kind="tweet",
            source=f"@{author}" if author else self.name,
            author=author,
            text=text,
            url=t.get("url") or (f"https://x.com/{author}/status/{t['id']}" if author else ""),
            published_at=_parse_time(t.get("createdAt", "")),
            extra={"stats": stats, "note": self.notes.get(author.lower(), "")},
        )

    async def poll(self) -> list[Item]:
        key = f"since:{self.name}"
        since = self.store.get(key)
        q = f"{self.query} since_id:{since}" if since else self.query
        tweets: list[dict] = []
        cursor = ""
        for _ in range(self.max_pages if since else 1):
            data = await self._get(q, cursor)
            tweets.extend(data.get("tweets") or [])
            if not data.get("has_next_page") or not data.get("next_cursor"):
                break
            cursor = data["next_cursor"]
        if tweets:
            newest = max(int(t["id"]) for t in tweets)
            if not since or newest > int(since):
                self.store.set(key, str(newest))
        return [self._to_item(t) for t in tweets if t.get("id")]


def build_twitter_sources(http: httpx.AsyncClient, store: Store, api_key: str, cfg: dict) -> list[TwitterSearch]:
    accounts = cfg.get("accounts") or []
    group_size = int(cfg.get("group_size", 15))
    interval = float(cfg.get("interval_seconds", 20))
    exclude_replies = cfg.get("exclude_replies", True)
    suffix = " -filter:replies" if exclude_replies else ""

    norm = []
    for a in accounts:
        if isinstance(a, str):
            norm.append({"handle": a.lstrip("@"), "note": ""})
        else:
            norm.append({"handle": str(a["handle"]).lstrip("@"), "note": a.get("note", "")})

    sources: list[TwitterSearch] = []
    for i in range(0, len(norm), group_size):
        group = norm[i : i + group_size]
        query = "(" + " OR ".join(f"from:{a['handle']}" for a in group) + ")" + suffix
        sources.append(
            TwitterSearch(
                http, store, api_key,
                name=f"twitter-accounts-{i // group_size + 1}",
                query=query,
                interval=interval,
                notes={a["handle"]: a["note"] for a in group},
            )
        )
    for j, s in enumerate(cfg.get("searches") or []):
        sources.append(
            TwitterSearch(
                http, store, api_key,
                name=f"twitter-search-{j + 1}",
                query=s["query"],
                interval=float(s.get("interval_seconds", interval * 2)),
            )
        )
    return sources
