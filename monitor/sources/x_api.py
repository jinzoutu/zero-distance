"""Optional official X recent-search reader.

Default monitoring stays on twitterapi.io. This module is used only when
``twitter.provider`` is ``x`` and ``X_API_BEARER_TOKEN`` is set. It never reads
``TWITTERAPI_IO_KEY`` and never exchanges an API key for a bearer.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone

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

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _cold_start(self) -> str:
        moment = self.now() - timedelta(seconds=max(float(self.interval), 1))
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _load_page(self, key: str) -> dict | None:
        raw = self.store.get(key) or ""
        if not raw:
            return None
        try:
            loaded = json.loads(raw)
        except Exception:
            return None
        return loaded if isinstance(loaded, dict) else None

    def _save_page(self, key: str, payload: dict | None) -> None:
        self.store.set(key, "" if not payload else json.dumps(payload, separators=(",", ":")))

    def _error_label(self, errors: list) -> str:
        first = errors[0] if errors else {}
        if not isinstance(first, dict):
            return "errors"
        status = first.get("status")
        title = first.get("title") or ""
        label = f"{status}" if status else (title or "errors")
        return _redact(str(label), self.bearer)

    def _items(self, posts: list[dict], users: dict[str, dict], tweets: dict[str, dict]) -> list[Item]:
        return [self._to_item(post, users, tweets) for post in posts if post.get("id")]

    def _remember(self, key: str, since: str, start: str, token: str, newest: str, used: str, stuck: bool = False) -> None:
        self._save_page(key, {
            "since": since, "start": start, "token": token,
            "newest": newest, "used": used, "stuck": stuck,
        })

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
        since_key = f"since:{self.name}"
        page_key = f"xpage:{self.name}"
        since = self.store.get(since_key)
        saved = self._load_page(page_key)
        if saved and (saved.get("stuck") or (saved.get("token") and saved.get("token") == saved.get("used"))):
            self._remember(page_key, str(saved.get("since") or since or ""), str(saved.get("start") or ""), str(saved.get("token") or ""), str(saved.get("newest") or ""), str(saved.get("used") or saved.get("token") or ""), True)
            raise self._fail("官方 X 读取游标没有前进，未推进水位", 30)

        window_since = str((saved or {}).get("since") or since or "")
        window_start = str((saved or {}).get("start") or "")
        resume = str((saved or {}).get("token") or "")
        newest = str((saved or {}).get("newest") or "")
        if not resume and not window_since and not window_start:
            window_start = self._cold_start()

        params = {
            "query": self.query,
            "max_results": "100",
            "tweet.fields": "created_at,public_metrics,referenced_tweets,author_id",
            "expansions": "author_id,referenced_tweets.id,referenced_tweets.id.author_id",
            "user.fields": "username,public_metrics",
        }
        if window_since:
            params["since_id"] = window_since
        elif window_start:
            params["start_time"] = window_start

        posts: list[dict] = []
        users: dict[str, dict] = {}
        tweets: dict[str, dict] = {}
        next_token = resume or None
        sent = ""
        fetched = 0
        while True:
            if fetched >= self.max_pages:
                self._remember(page_key, window_since, window_start, next_token or "", newest, sent, False)
                return self._items(posts, users, tweets)
            page_params = dict(params)
            if next_token:
                page_params["next_token"] = next_token
            sent = next_token or ""
            try:
                data = await self._get(page_params)
            except SourceError:
                if posts:
                    self._remember(page_key, window_since, window_start, sent, newest, "", False)
                    return self._items(posts, users, tweets)
                if window_start and not window_since:
                    self._remember(page_key, "", window_start, resume, newest, "", False)
                raise
            if not isinstance(data, dict):
                data = {}
            errors = data.get("errors") or []
            if not isinstance(errors, list):
                errors = []
            if errors and not (data.get("data") or []):
                if posts:
                    self._remember(page_key, window_since, window_start, sent, newest, "", False)
                    return self._items(posts, users, tweets)
                if window_start and not window_since:
                    self._remember(page_key, "", window_start, resume, newest, "", False)
                raise self._fail(f"官方 X 读取响应错误 ({self._error_label(errors)})", 60)
            if errors:
                log.warning("官方 X 读取响应含 errors status=%s", self._error_label(errors))
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            if not newest and meta.get("newest_id"):
                newest = str(meta.get("newest_id"))
            new_token = meta.get("next_token") or ""
            if sent and new_token == sent:
                self._remember(page_key, window_since, window_start, sent, newest, sent, True)
                if posts:
                    return self._items(posts, users, tweets)
                raise self._fail("官方 X 读取游标没有前进，未推进水位", 30)
            posts.extend(data.get("data") or [])
            included = data.get("includes") or {}
            for user in included.get("users") or []:
                if isinstance(user, dict) and user.get("id"):
                    users[user["id"]] = user
            for tweet in included.get("tweets") or []:
                if isinstance(tweet, dict) and tweet.get("id"):
                    tweets[tweet["id"]] = tweet
            fetched += 1
            next_token = new_token or None
            if not next_token:
                break
        items = self._items(posts, users, tweets)
        if newest and str(newest).isdigit() and (not since or int(newest) > int(since)):
            self.store.set(since_key, str(newest))
            self._save_page(page_key, None)
        elif window_start and not window_since:
            self._remember(page_key, "", window_start, "", "", "", False)
        else:
            self._save_page(page_key, None)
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
