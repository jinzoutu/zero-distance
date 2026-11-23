"""Tweets via the official X API v2 recent search (https://docs.x.com/x-api/posts/search-recent-posts).

Same idea as twitter.py: accounts are grouped into OR-queries ("from:a OR from:b ...") and polled
with since_id, so each poll only returns posts we have not seen yet. Item uids stay "tw:<id>", so
switching provider does not re-push old tweets.

Auth (app-only): either X_BEARER_TOKEN, or X_API_KEY + X_API_SECRET, which we exchange for a
bearer token once at startup (POST /oauth2/token, client_credentials).
"""
from __future__ import annotations

import base64
import logging
import time
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from ..models import Item
from ..store import Store
from .base import Source, SourceError

log = logging.getLogger(__name__)

API = "https://api.x.com/2/tweets/search/recent"
TOKEN_URL = "https://api.x.com/oauth2/token"
MAX_QUERY_LEN = 512  # self-serve / pay-per-use limit; Pro allows 1024

PARAMS = {
    "max_results": "100",
    "tweet.fields": "created_at,public_metrics,referenced_tweets,author_id,note_tweet",
    "expansions": "author_id,referenced_tweets.id,referenced_tweets.id.author_id",
    "user.fields": "username,public_metrics",
}


class XAuth:
    """Holds the bearer token. Shared by all X sources."""

    def __init__(self, bearer: str = "", api_key: str = "", api_secret: str = ""):
        self.bearer = bearer
        self.api_key = api_key
        self.api_secret = api_secret

    async def token(self, http: httpx.AsyncClient) -> str:
        if self.bearer:
            return self.bearer
        cred = base64.b64encode(f"{quote(self.api_key)}:{quote(self.api_secret)}".encode()).decode()
        r = await http.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {cred}", "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            content="grant_type=client_credentials",
            timeout=20,
        )
        if r.status_code in (401, 403):
            raise SourceError(f"X API key/secret 无效，换取 bearer token 失败 ({r.status_code})", backoff=3600)
        r.raise_for_status()
        self.bearer = r.json()["access_token"]
        log.info("X API: 已用 API key/secret 换到 bearer token")
        return self.bearer


def _parse_time(s: str) -> datetime:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return datetime.now(timezone.utc)


def _full_text(t: dict) -> str:
    # 超过 280 字的长推文，完整内容在 note_tweet 里
    return ((t.get("note_tweet") or {}).get("text")) or t.get("text", "")


class XApiSearch(Source):
    def __init__(
        self,
        http: httpx.AsyncClient,
        store: Store,
        auth: XAuth,
        name: str,
        query: str,
        interval: float,
        notes: dict[str, str] | None = None,
        max_pages: int = 3,
    ):
        super().__init__(http, store)
        self.auth = auth
        self.name = name
        self.query = query
        self.interval = interval
        self.notes = {k.lower(): v for k, v in (notes or {}).items()}
        self.max_pages = max_pages

    async def _get(self, params: dict) -> dict:
        token = await self.auth.token(self.http)
        r = await self.http.get(API, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        if r.status_code == 429:
            reset = float(r.headers.get("x-rate-limit-reset") or 0)
            wait = max(reset - time.time(), 30) if reset else 60
            raise SourceError(f"X API 限流 (429)，{int(wait)} 秒后恢复", backoff=wait)
        if r.status_code == 401:
            raise SourceError("X API 认证失败 (401)：检查 X_BEARER_TOKEN / X_API_KEY", backoff=3600)
        if r.status_code == 402:
            raise SourceError("X API 额度用完 (402)，请到 developer console 充值", backoff=1800)
        if r.status_code == 403:
            raise SourceError(f"X API 拒绝访问 (403)：当前套餐可能不含搜索接口。{r.text[:120]}", backoff=3600)
        if r.status_code == 400:
            raise SourceError(f"X API 请求有误 (400)：{r.text[:160]}", backoff=3600)
        r.raise_for_status()
        return r.json()

    def _to_item(self, t: dict, users: dict[str, dict], tweets: dict[str, dict]) -> Item:
        user = users.get(t.get("author_id", ""), {})
        author = user.get("username", "")
        text = _full_text(t)
        for ref in t.get("referenced_tweets") or []:
            rt = tweets.get(ref.get("id", ""))
            if not rt:
                continue
            rt_author = users.get(rt.get("author_id", ""), {}).get("username", "")
            if ref.get("type") == "retweeted":
                text = f"转推 @{rt_author}: {_full_text(rt)}"  # v2 里转推的 text 会被截断，用原推全文
            elif ref.get("type") == "quoted":
                text += f"\n\n[引用 @{rt_author}]: {_full_text(rt)}"
        m = t.get("public_metrics") or {}
        stats = f"赞{m.get('like_count', 0)} 转{m.get('retweet_count', 0)}"
        if m.get("impression_count"):
            stats += f" 浏览{m['impression_count']}"
        followers = (user.get("public_metrics") or {}).get("followers_count")
        if followers:
            stats += f" 作者粉丝{followers}"
        return Item(
            uid=f"tw:{t['id']}",
            kind="tweet",
            source=f"@{author}" if author else self.name,
            author=author,
            text=text,
            url=f"https://x.com/{author or 'i/web'}/status/{t['id']}",
            published_at=_parse_time(t.get("created_at", "")),
            extra={"stats": stats, "note": self.notes.get(author.lower(), "")},
        )

    async def poll(self) -> list[Item]:
        key = f"since:{self.name}"
        since = self.store.get(key)
        params = {**PARAMS, "query": self.query}
        if since:
            params["since_id"] = since
        else:
            params["max_results"] = "10"  # 第一次只要最近几条做历史，省额度
        tweets: list[dict] = []
        users: dict[str, dict] = {}
        refs: dict[str, dict] = {}
        for _ in range(self.max_pages if since else 1):
            data = await self._get(params)
            tweets.extend(data.get("data") or [])
            inc = data.get("includes") or {}
            users.update({u["id"]: u for u in inc.get("users") or []})
            refs.update({x["id"]: x for x in inc.get("tweets") or []})
            nxt = (data.get("meta") or {}).get("next_token")
            if not nxt:
                break
            params["next_token"] = nxt
        if tweets:
            newest = max(int(t["id"]) for t in tweets)
            if not since or newest > int(since):
                self.store.set(key, str(newest))
        return [self._to_item(t, users, refs) for t in tweets if t.get("id")]


def build_x_sources(http: httpx.AsyncClient, store: Store, auth: XAuth, cfg: dict) -> list[XApiSearch]:
    accounts = cfg.get("accounts") or []
    group_size = int(cfg.get("group_size", 15))
    interval = float(cfg.get("interval_seconds", 20))
    suffix = " -is:reply" if cfg.get("exclude_replies", True) else ""

    handles: list[tuple[str, str]] = []
    for a in accounts:
        if isinstance(a, str):
            handles.append((a.lstrip("@"), ""))
        else:
            handles.append((str(a["handle"]).lstrip("@"), a.get("note", "")))

    # 按数量分组，同时保证每条查询不超过 X 的长度上限
    groups: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    for h in handles:
        trial = cur + [h]
        q = "(" + " OR ".join(f"from:{x[0]}" for x in trial) + ")" + suffix
        if cur and (len(trial) > group_size or len(q) > MAX_QUERY_LEN):
            groups.append(cur)
            cur = [h]
        else:
            cur = trial
    if cur:
        groups.append(cur)

    sources: list[XApiSearch] = []
    for i, group in enumerate(groups):
        query = "(" + " OR ".join(f"from:{h}" for h, _ in group) + ")" + suffix
        sources.append(
            XApiSearch(http, store, auth, name=f"twitter-accounts-{i + 1}", query=query, interval=interval,
                       notes={h: n for h, n in group})
        )
    for j, s in enumerate(cfg.get("searches") or []):
        sources.append(
            XApiSearch(http, store, auth, name=f"twitter-search-{j + 1}", query=s["query"],
                       interval=float(s.get("interval_seconds", interval * 2)))
        )
    return sources
