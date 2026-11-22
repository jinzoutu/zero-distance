"""Optional official X recent-search reader.

Default monitoring stays on twitterapi.io. This module is used only when
``twitter.provider`` is ``x`` and ``X_API_BEARER_TOKEN`` is set. It never reads
``TWITTERAPI_IO_KEY`` and never exchanges an API key for a bearer.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

import httpx

from ..models import Item
from ..store import Store
from .base import Source, SourceError
from .twitter import build_twitter_sources

log = logging.getLogger(__name__)

RECENT_URL = "https://api.x.com/2/tweets/search/recent"
_UNSUPPORTED = ("-filter:replies", "min_faves:", "min_retweets:", "since_id:")


def _redact(text: str, secret: str) -> str:
    cleaned = (text or "").replace("\n", " ")
    if secret:
        cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned[:180]


def _unsupported_operator(query: str) -> str | None:
    lowered = query.lower()
    for marker in _UNSUPPORTED:
        if marker in lowered:
            return marker
    return None


def _retry_backoff(response: httpx.Response) -> float:
    reset = response.headers.get("x-rate-limit-reset")
    if reset:
        try:
            wait = float(reset) - time.time()
        except ValueError:
            wait = 0
        if wait > 0:
            return min(wait, 900.0)
    return 30.0


def _parse_time(value: str) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return datetime.now(timezone.utc)


def _accounts(cfg: dict) -> list[dict]:
    rows = []
    for raw in cfg.get("accounts") or []:
        if isinstance(raw, str):
            rows.append({"handle": raw.lstrip("@"), "note": ""})
        else:
            rows.append({"handle": str(raw["handle"]).lstrip("@"), "note": raw.get("note", "")})
    return rows


class OfficialReadBlocked(Source):
    """Shown in source status. poll() does not touch the network."""

    interval = 300

    def __init__(self, http: httpx.AsyncClient, store: Store, reason: str, name: str = "x-official-blocked"):
        super().__init__(http, store)
        self.name = name
        self.reason = reason
        self.last_error = reason

    async def poll(self) -> list[Item]:
        raise SourceError(self.reason, backoff=3600)


class XRecentSearch(Source):
    def __init__(
        self,
        http: httpx.AsyncClient,
        store: Store,
        bearer: str,
        name: str,
        query: str,
        interval: float,
        notes: dict[str, str] | None = None,
        max_pages: int = 3,
    ):
        super().__init__(http, store)
        self.bearer = bearer
        self.name = name
        self.query = query
        self.interval = interval
        self.notes = {k.lower(): v for k, v in (notes or {}).items()}
        self.max_pages = max_pages

    def _fail(self, message: str, backoff: float) -> SourceError:
        return SourceError(_redact(message, self.bearer), backoff=backoff)

    async def _get(self, params: dict) -> dict:
        try:
            response = await self.http.get(
                RECENT_URL,
                params=params,
                headers={"Authorization": f"Bearer {self.bearer}"},
                timeout=20,
            )
        except Exception as exc:
            raise self._fail(f"官方 X 读取请求失败 ({type(exc).__name__})", 30) from None
        if response.status_code == 429:
            raise self._fail("官方 X 读取限流 (429)", _retry_backoff(response))
        if response.status_code == 401:
            raise self._fail("官方 X 读取凭证无效 (401)", 3600)
        if response.status_code >= 400:
            raise self._fail(f"官方 X 读取失败 ({response.status_code})", 60)
        return response.json()

    def _to_item(self, post: dict, users: dict[str, dict], tweets: dict[str, dict]) -> Item:
        author = (users.get(post.get("author_id") or "") or {}).get("username") or ""
        text = post.get("text") or ""
        for ref in post.get("referenced_tweets") or []:
            if ref.get("type") != "retweeted":
                continue
            original = tweets.get(ref.get("id") or "") or {}
            if original.get("text"):
                who = (users.get(original.get("author_id") or "") or {}).get("username") or ""
                text = f"转推 @{who}: {original.get('text', '')}"
        for ref in post.get("referenced_tweets") or []:
            if ref.get("type") != "quoted":
                continue
            quoted = tweets.get(ref.get("id") or "") or {}
            if quoted.get("text"):
                who = (users.get(quoted.get("author_id") or "") or {}).get("username") or ""
                text += f"\n\n[引用 @{who}]: {quoted.get('text', '')}"
        metrics = post.get("public_metrics") or {}
        stats = f"赞{metrics.get('like_count', 0)} 转{metrics.get('retweet_count', 0)}"
        if "impression_count" in metrics:
            stats += f" 浏览{metrics['impression_count']}"
        followers = ((users.get(post.get("author_id") or "") or {}).get("public_metrics") or {}).get("followers_count")
        if followers:
            stats += f" 作者粉丝{followers}"
        return Item(
            uid=f"tw:{post['id']}",
            kind="tweet",
            source=f"@{author}" if author else self.name,
            author=author,
            text=text,
            url=f"https://x.com/{author}/status/{post['id']}" if author else "",
            published_at=_parse_time(post.get("created_at") or ""),
            extra={"stats": stats, "note": self.notes.get(author.lower(), "")},
        )

    async def poll(self) -> list[Item]:
        key = f"since:{self.name}"
        since = self.store.get(key)
        params = {
            "query": self.query,
            "max_results": "100",
            "tweet.fields": "created_at,public_metrics,referenced_tweets,author_id",
            "expansions": "author_id,referenced_tweets.id,referenced_tweets.id.author_id",
            "user.fields": "username,public_metrics",
        }
        if since:
            params["since_id"] = since
        posts: list[dict] = []
        users: dict[str, dict] = {}
        tweets: dict[str, dict] = {}
        first_newest = None
        next_token = None
        page = 0
        while True:
            page += 1
            # Leave the watermark unchanged when the window is longer than this
            # poll. Moving since_id to the newest id here would skip the tail.
            if page > self.max_pages:
                raise self._fail("官方 X 读取分页未完成，未推进水位", 30)
            page_params = dict(params)
            if next_token:
                page_params["next_token"] = next_token
            data = await self._get(page_params)
            if page == 1:
                first_newest = (data.get("meta") or {}).get("newest_id")
            posts.extend(data.get("data") or [])
            included = data.get("includes") or {}
            for user in included.get("users") or []:
                if user.get("id"):
                    users[user["id"]] = user
            for tweet in included.get("tweets") or []:
                if tweet.get("id"):
                    tweets[tweet["id"]] = tweet
            next_token = (data.get("meta") or {}).get("next_token") or None
            if not next_token:
                break
        items = [self._to_item(post, users, tweets) for post in posts if post.get("id")]
        if first_newest and str(first_newest).isdigit() and (not since or int(first_newest) > int(since)):
            self.store.set(key, str(first_newest))
        return items


def build_x_sources(http: httpx.AsyncClient, store: Store, bearer: str, cfg: dict) -> list[Source]:
    group_size = int(cfg.get("group_size", 15))
    interval = float(cfg.get("interval_seconds", 20))
    suffix = " -is:reply" if cfg.get("exclude_replies", True) else ""
    accounts = _accounts(cfg)
    sources: list[Source] = []
    for index in range(0, len(accounts), group_size):
        group = accounts[index : index + group_size]
        query = "(" + " OR ".join(f"from:{row['handle']}" for row in group) + ")" + suffix
        name = f"x-accounts-{index // group_size + 1}"
        sources.append(_source_for_query(
            http, store, bearer, name, query, interval,
            notes={row["handle"]: row["note"] for row in group},
        ))
    for index, search in enumerate(cfg.get("searches") or []):
        sources.append(_source_for_query(
            http, store, bearer, f"x-search-{index + 1}", search["query"],
            float(search.get("interval_seconds", interval * 2)),
        ))
    return sources


def _source_for_query(
    http: httpx.AsyncClient,
    store: Store,
    bearer: str,
    name: str,
    query: str,
    interval: float,
    notes: dict[str, str] | None = None,
) -> Source:
    marker = _unsupported_operator(query)
    if marker:
        return OfficialReadBlocked(
            http, store,
            f"官方查询含有不支持的运算符 {marker}，未发送请求。",
            name=name,
        )
    return XRecentSearch(http, store, bearer, name, query, interval, notes)


def select_twitter_sources(cfg: dict, http: httpx.AsyncClient, store: Store) -> list[Source]:
    """Pick third-party polling or official recent search. Missing official credentials do not fall back."""
    if not cfg.get("enabled", True):
        return []
    provider = str(cfg.get("provider") or "twitterapi.io").strip().lower()
    if provider == "twitterapi.io":
        api_key = os.environ.get("TWITTERAPI_IO_KEY", "")
        if api_key:
            return build_twitter_sources(http, store, api_key, cfg)
        log.warning("TWITTERAPI_IO_KEY 未设置，跳过推特监控")
        return []
    if provider == "x":
        bearer = os.environ.get("X_API_BEARER_TOKEN", "").strip()
        if not bearer:
            log.error("twitter.provider=x 但未设置 X_API_BEARER_TOKEN，官方读取已关闭，不会回退到第三方，也不会发请求")
            return [OfficialReadBlocked(
                http, store,
                "官方 X 读取已打开，但未设置 X_API_BEARER_TOKEN。未发送请求，也未回退到第三方。",
            )]
        return build_x_sources(http, store, bearer, cfg)
    log.error("未知 twitter.provider，推特监控已关闭，不会回退到第三方，也不会发请求")
    return [OfficialReadBlocked(
        http, store,
        "未知 twitter.provider，推特监控已关闭，不会回退到第三方，也不会发请求。",
    )]
