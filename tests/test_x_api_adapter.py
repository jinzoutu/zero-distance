"""Official X recent-search adapter. Offline mocks only.

These tests must not call api.x.com, twitterapi.io, or any token endpoint.
Credential strings below are fixtures, not real keys.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import yaml

from monitor.sources.base import SourceError
from monitor.sources.twitter import TwitterSearch
from monitor.sources.x_api import select_twitter_sources
from monitor.store import Store
from monitor.web import WebServer

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_BEARER = "unit-test-bearer"
FIXTURE_THIRD_PARTY = "unit-test-third-party-key"
RECENT = "https://api.x.com/2/tweets/search/recent"


def _accounts():
    return [
        {"handle": "alice", "note": "甲"},
        {"handle": "bob", "note": "乙"},
    ]


def _cfg(**twitter):
    base = {
        "enabled": True,
        "accounts": _accounts(),
        "group_size": 20,
        "interval_seconds": 30,
        "exclude_replies": True,
        "searches": [],
    }
    base.update(twitter)
    return {"twitter": base, "news": {"feeds": []}, "exchanges": {"binance": False, "okx": False, "bybit": False}}


class Sink:
    def __init__(self, responder):
        self.requests: list[httpx.Request] = []
        self._responder = responder

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responder(request)

    def urls(self) -> list[str]:
        return [str(r.url.copy_with(query=None)) for r in self.requests]


def _client(sink: Sink) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(sink.handler))


def _json_ok(payload: dict):
    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return respond


def _page(tweet_id: str, newest: str, nxt: str | None = None) -> dict:
    body = {
        "data": [
            {
                "id": tweet_id,
                "text": f"text-{tweet_id}",
                "author_id": "9",
                "created_at": "2026-11-22T01:02:03.000Z",
                "public_metrics": {"like_count": 1, "retweet_count": 2},
            }
        ],
        "includes": {"users": [{"id": "9", "username": "alice", "public_metrics": {"followers_count": 8}}]},
        "meta": {"newest_id": newest, "oldest_id": tweet_id, "result_count": 1},
    }
    if nxt:
        body["meta"]["next_token"] = nxt
    return body


def _run(coro):
    return asyncio.run(coro)


def test_env_template_and_gitignore() -> None:
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in ignore
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert "TWITTERAPI_IO_KEY=" in example
    assert "X_API_BEARER_TOKEN=" in example
    for line in example.splitlines():
        if line.startswith("X_API_BEARER_TOKEN="):
            assert line == "X_API_BEARER_TOKEN="
    assert "oauth2/token" not in (ROOT / "monitor" / "sources" / "x_api.py").read_text(encoding="utf-8")
    assert "api.twitterapi.io" not in (ROOT / "monitor" / "sources" / "x_api.py").read_text(encoding="utf-8")


def test_repo_config_stays_on_third_party() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert (cfg.get("twitter") or {}).get("provider", "twitterapi.io") == "twitterapi.io"


def test_analysis_keyword_stays_compatible(tmp_path: Path) -> None:
    main_src = (ROOT / "monitor" / "__main__.py").read_text(encoding="utf-8")
    assert "analysis=analyzer is not None" in main_src
    assert "select_twitter_sources" in main_src
    on = WebServer(Store(tmp_path / "on.db"), [], "127.0.0.1", 0, None, analysis=True)
    off = WebServer(Store(tmp_path / "off.db"), [], "127.0.0.1", 0, None)
    assert on.analysis is True
    assert off.analysis is False


def test_default_provider_keeps_twitterapi_polling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"tweets": [{"id": "55", "text": "hi", "author": {"userName": "alice"}, "createdAt": "Sun Nov 22 01:02:03 +0000 2026"}]})

    async def body() -> None:
        store = Store(tmp_path / "third.db")
        store.set("since:twitter-accounts-1", "50")
        async with _client(type("S", (), {"handler": staticmethod(respond)})()) as http:
            sources = select_twitter_sources(_cfg()["twitter"], http, store)
            assert sources and all(isinstance(s, TwitterSearch) for s in sources)
            items = await sources[0].poll()
        assert items and items[0].uid == "tw:55"
        request = seen[0]
        assert request.url.host == "api.twitterapi.io"
        assert request.headers["X-API-Key"] == FIXTURE_THIRD_PARTY
        assert "Authorization" not in request.headers
        assert "since_id:50" in request.url.params["query"]
        assert "-filter:replies" in request.url.params["query"]
        assert FIXTURE_BEARER not in str(request.url)

    _run(body())


def test_official_recent_search_uses_bearer_params_and_mapping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    pages = {
        0: _page("300", "300", "page-2"),
        1: _page("250", "250", None),
    }
    sink_requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sink_requests.append(request)
        payload = pages[0] if "next_token" not in request.url.params else pages[1]
        if "next_token" not in request.url.params:
            payload = {
                "data": [
                    {
                        "id": "300",
                        "text": "main",
                        "author_id": "1",
                        "created_at": "2026-11-22T01:02:03.000Z",
                        "public_metrics": {"like_count": 3, "retweet_count": 4, "impression_count": 9},
                        "referenced_tweets": [
                            {"type": "retweeted", "id": "199"},
                            {"type": "quoted", "id": "198"},
                        ],
                    }
                ],
                "includes": {
                    "users": [
                        {"id": "1", "username": "alice", "public_metrics": {"followers_count": 10}},
                        {"id": "2", "username": "bob"},
                        {"id": "3", "username": "cara"},
                    ],
                    "tweets": [
                        {"id": "199", "text": "hello", "author_id": "2"},
                        {"id": "198", "text": "orig", "author_id": "3"},
                    ],
                },
                "meta": {"newest_id": "300", "oldest_id": "300", "result_count": 1, "next_token": "page-2"},
            }
        return httpx.Response(200, json=payload)

    async def body() -> None:
        store = Store(tmp_path / "x.db")
        store.set("since:x-accounts-1", "100")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            assert not any(isinstance(s, TwitterSearch) for s in sources)
            items = await sources[0].poll()
        assert [it.uid for it in items] == ["tw:300", "tw:250"]
        assert items[0].author == "alice"
        assert items[0].source == "@alice"
        assert items[0].text.startswith("转推 @bob: hello")
        assert "[引用 @cara]: orig" in items[0].text
        assert items[0].extra["note"] == "甲"
        assert "赞3" in items[0].extra["stats"]
        assert "转4" in items[0].extra["stats"]
        assert "浏览9" in items[0].extra["stats"]
        assert "作者粉丝10" in items[0].extra["stats"]
        assert items[0].published_at.year == 2026
        assert store.get("since:x-accounts-1") == "300"
        assert len(sink_requests) == 2
        first, second = sink_requests
        for request in (first, second):
            assert str(request.url.copy_with(query=None)) == RECENT
            assert request.headers["Authorization"] == f"Bearer {FIXTURE_BEARER}"
            assert "X-API-Key" not in request.headers
            assert FIXTURE_THIRD_PARTY not in str(request.url)
            assert "since_id:" not in request.url.params["query"]
            assert "-is:reply" in request.url.params["query"]
            assert "-filter:replies" not in request.url.params["query"]
            assert "min_faves" not in request.url.params["query"]
            assert "min_retweets" not in request.url.params["query"]
            assert request.url.params["since_id"] == "100"
            assert "author_id" in request.url.params.get("expansions", "")
            assert "created_at" in request.url.params.get("tweet.fields", "")
        assert "next_token" not in first.url.params
        assert second.url.params["next_token"] == "page-2"
        assert "from:alice" in first.url.params["query"]
        assert "from:bob" in first.url.params["query"]

    caplog.set_level(logging.DEBUG)
    _run(body())
    assert FIXTURE_BEARER not in caplog.text
    assert FIXTURE_THIRD_PARTY not in caplog.text


def test_official_without_bearer_sends_nothing_and_does_not_fall_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    monkeypatch.delenv("X_API_BEARER_TOKEN", raising=False)

    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request {request.url}")

    async def body() -> None:
        store = Store(tmp_path / "closed.db")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            assert sources
            assert not any(isinstance(s, TwitterSearch) for s in sources)
            assert sources[0].last_error
            with pytest.raises(SourceError) as caught:
                await sources[0].poll()
        assert "unit-test" not in str(caught.value)
        assert "回退" in sources[0].last_error or "回退" in str(caught.value)

    caplog.set_level(logging.DEBUG)
    _run(body())
    assert FIXTURE_THIRD_PARTY not in caplog.text
    assert FIXTURE_BEARER not in caplog.text


def test_blank_bearer_is_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", "   ")
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)

    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(request.url)

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, Store(tmp_path / "blank.db"))
            assert not any(isinstance(s, TwitterSearch) for s in sources)
            with pytest.raises(SourceError):
                await sources[0].poll()

    _run(body())


def test_rejected_operators_are_not_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    monkeypatch.delenv("TWITTERAPI_IO_KEY", raising=False)
    seen: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params.get("query", ""))
        return httpx.Response(200, json={"meta": {"result_count": 0}})

    async def body() -> None:
        cfg = _cfg(
            provider="x",
            searches=[{"query": "bitcoin min_faves:3 -filter:replies min_retweets:1 since_id:9"}],
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(cfg["twitter"], http, Store(tmp_path / "ops.db"))
            for source in sources:
                try:
                    await source.poll()
                except SourceError:
                    pass
        assert seen
        for query in seen:
            assert "min_faves" not in query
            assert "min_retweets" not in query
            assert "-filter:replies" not in query
            assert "since_id:" not in query

    _run(body())


def test_rate_limit_backoff_redacts_bearer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    monkeypatch.delenv("TWITTERAPI_IO_KEY", raising=False)
    reset = int(time.time()) + 180

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-rate-limit-reset": str(reset)},
            json={"detail": FIXTURE_BEARER, "title": "Too Many Requests"},
        )

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, Store(tmp_path / "limit.db"))
            with pytest.raises(SourceError) as caught:
                await sources[0].poll()
        err = caught.value
        assert err.backoff >= 120
        assert FIXTURE_BEARER not in str(err)
        assert "429" in str(err)

    _run(body())


def test_unauthorized_redacts_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": FIXTURE_BEARER})

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, Store(tmp_path / "auth.db"))
            with pytest.raises(SourceError) as caught:
                await sources[0].poll()
        assert "401" in str(caught.value)
        assert FIXTURE_BEARER not in str(caught.value)

    _run(body())


def test_missing_impression_count_omits_view_stat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_page("7", "7"))

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x", exclude_replies=False)["twitter"], http, Store(tmp_path / "view.db"))
            items = await sources[0].poll()
        assert "浏览" not in items[0].extra["stats"]
        assert "-is:reply" not in sources[0].query

    _run(body())


def test_unknown_provider_does_not_call_third_party(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    monkeypatch.delenv("X_API_BEARER_TOKEN", raising=False)

    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError(request.url)

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="not-a-provider")["twitter"], http, Store(tmp_path / "bad.db"))
            assert not any(isinstance(s, TwitterSearch) for s in sources)
            with pytest.raises(SourceError):
                await sources[0].poll()

    caplog.set_level(logging.DEBUG)
    _run(body())
    assert "not-a-provider" not in caplog.text
    assert FIXTURE_THIRD_PARTY not in caplog.text


def _paged(ids: list[str], newest: str) -> dict:
    """Newest-first pages. The last page has no next_token."""
    pages = []
    for index, tweet_id in enumerate(ids):
        token = f"more-{index + 1}" if index + 1 < len(ids) else None
        pages.append(_page(tweet_id, newest if index == 0 else tweet_id, token))
    return pages


def test_unfinished_pages_do_not_skip_the_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    pages = _paged(["30", "20", "10"], "30")
    seen: list[str] = []
    starts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.params.get("next_token", ""))
        starts.append(request.url.params.get("start_time", ""))
        assert request.url.params.get("since_id") == "1"
        index = 0 if "next_token" not in request.url.params else int(request.url.params["next_token"].split("-")[1])
        return httpx.Response(200, json=pages[index])

    async def body() -> None:
        store = Store(tmp_path / "tail.db")
        store.set("since:x-accounts-1", "1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            sources[0].max_pages = 2
            first = await sources[0].poll()
            assert [it.uid for it in first] == ["tw:30", "tw:20"]
            assert store.get("since:x-accounts-1") == "1"
            restarted = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            second = await restarted[0].poll()
        assert [it.uid for it in second] == ["tw:10"]
        assert store.get("since:x-accounts-1") == "30"
        assert seen == ["", "more-1", "more-2"]
        assert starts == ["", "", ""]

    _run(body())


def test_cursor_failure_retries_the_same_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    calls = {"n": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 2:
            return httpx.Response(500, json={"error": FIXTURE_BEARER})
        if "next_token" not in request.url.params:
            return httpx.Response(200, json=_page("30", "30", "more-1"))
        return httpx.Response(200, json=_page("10", "10"))

    async def body() -> None:
        store = Store(tmp_path / "retry.db")
        store.set("since:x-accounts-1", "1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            first = await sources[0].poll()
            assert [it.uid for it in first] == ["tw:30"]
            assert store.get("since:x-accounts-1") == "1"
            restarted = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            second = await restarted[0].poll()
        assert [it.uid for it in second] == ["tw:10"]
        assert store.get("since:x-accounts-1") == "30"
        assert calls["n"] == 3

    _run(body())


def test_first_window_follows_every_page_before_moving_since(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    pages = _paged(["30", "10"], "30")

    starts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        index = 0 if "next_token" not in request.url.params else 1
        assert request.url.params.get("since_id") is None
        starts.append(request.url.params["start_time"])
        return httpx.Response(200, json=pages[index])

    async def body() -> None:
        store = Store(tmp_path / "first.db")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)
            sources[0].now = lambda: datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
            items = await sources[0].poll()
        assert [it.uid for it in items] == ["tw:30", "tw:10"]
        assert store.get("since:x-accounts-1") == "30"
        assert starts == ["2026-11-22T11:59:30Z", "2026-11-22T11:59:30Z"]

    _run(body())


def test_default_config_never_calls_official_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    hosts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"tweets": []})

    async def body() -> None:
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        assert cfg["twitter"]["provider"] == "twitterapi.io"
        assert cfg["analysis"]["enabled"] is False
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(cfg["twitter"], http, Store(tmp_path / "default.db"))
            assert sources and all(isinstance(s, TwitterSearch) for s in sources)
            for source in sources:
                await source.poll()
        assert hosts
        assert set(hosts) == {"api.twitterapi.io"}

    _run(body())


def test_runner_log_redacts_bearer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)

    def respond(request: httpx.Request) -> httpx.Response:
        raise httpx.TransportError(f"transport failed {FIXTURE_BEARER}")

    async def body() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = select_twitter_sources(_cfg(provider="x")["twitter"], http, Store(tmp_path / "log.db"))
            task = asyncio.create_task(sources[0].run(asyncio.Queue(), 60))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert FIXTURE_BEARER not in sources[0].last_error

    caplog.set_level(logging.DEBUG)
    _run(body())
    assert FIXTURE_BEARER not in caplog.text


def test_cold_start_keeps_the_same_start_when_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    starts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.x.com"
        assert "since_id" not in request.url.params
        starts.append(request.url.params["start_time"])
        return httpx.Response(200, json={"meta": {"result_count": 0}})

    async def body() -> None:
        store = Store(tmp_path / "empty.db")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            first = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            first.now = lambda: datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
            assert await first.poll() == []
            assert store.get("since:x-accounts-1") is None
            second = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            second.now = lambda: datetime(2026, 11, 22, 13, 0, tzinfo=timezone.utc)
            assert await second.poll() == []
        assert starts == ["2026-11-22T11:59:30Z", "2026-11-22T11:59:30Z"]

    _run(body())


def test_request_budget_resumes_without_duplicates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    pages = _paged(["50", "40", "30", "20", "10"], "50")
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.params.get("next_token", ""))
        index = 0 if "next_token" not in request.url.params else int(request.url.params["next_token"].split("-")[1])
        return httpx.Response(200, json=pages[index])

    async def body() -> None:
        store = Store(tmp_path / "budget.db")
        store.set("since:x-accounts-1", "1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            source = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            assert source.max_pages == 3
            first = await source.poll()
            assert [it.uid for it in first] == ["tw:50", "tw:40", "tw:30"]
            assert store.get("since:x-accounts-1") == "1"
            restarted = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            second = await restarted.poll()
        assert [it.uid for it in second] == ["tw:20", "tw:10"]
        assert store.get("since:x-accounts-1") == "50"
        assert calls == ["", "more-1", "more-2", "more-3", "more-4"]
        assert len({*calls}) == len(calls)

    _run(body())


def test_stuck_cursor_makes_no_further_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    calls = {"n": 0}

    def respond(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        token = "again" if "next_token" not in request.url.params else request.url.params["next_token"]
        return httpx.Response(200, json=_page("30" if calls["n"] == 1 else "29", "30", token))

    async def body() -> None:
        store = Store(tmp_path / "stuck.db")
        store.set("since:x-accounts-1", "1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            source = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            source.max_pages = 3
            first = await source.poll()
            assert [it.uid for it in first] == ["tw:30"]
            assert store.get("since:x-accounts-1") == "1"
            made = calls["n"]
            restarted = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            with pytest.raises(SourceError) as caught:
                await restarted.poll()
            assert "前进" in str(caught.value)
            assert FIXTURE_BEARER not in str(caught.value)
            assert calls["n"] == made

    _run(body())


def test_errors_without_posts_are_not_a_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"title": FIXTURE_BEARER, "status": 400}], "meta": {"next_token": "more-1"}})

    async def body() -> None:
        store = Store(tmp_path / "err.db")
        store.set("since:x-accounts-1", "1")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            source = select_twitter_sources(_cfg(provider="x")["twitter"], http, store)[0]
            with pytest.raises(SourceError) as caught:
                await source.poll()
        assert "400" in str(caught.value)
        assert FIXTURE_BEARER not in str(caught.value)
        assert store.get("since:x-accounts-1") == "1"

    _run(body())
