"""xAI analyzer, hourly budget, and the page payload. No real API key."""
from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest

from monitor.analyzer_xai import DEFAULT_MODEL, XaiAnalyzer
from monitor.models import Item
from monitor.store import Store
from monitor.web import WebServer


def _item(uid: str = "tw:1", kind: str = "tweet", text: str = "Binance will list ABC") -> Item:
    return Item(uid=uid, kind=kind, source="@binance", text=text, url=f"https://example.test/{uid}", author="binance")


def _result(index: int, score: int, assets: list[str]) -> dict:
    return {
        "index": index,
        "score": score,
        "is_duplicate": False,
        "category": "上币",
        "direction": "利多",
        "assets": assets,
        "horizon": "即时(分钟级)",
        "headline": f"标题{index}",
        "analysis": "影响逻辑",
        "risk": "需核实",
    }


def _body(results: list[dict], usage: dict | None = None) -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": json.dumps({"results": results}, ensure_ascii=False)}}],
        "usage": usage or {"prompt_tokens": 11, "completion_tokens": 22, "total_tokens": 33},
    }


def _analyzer(handler, api_key: str = "test-key", base_url: str = "http://xai.test/v1") -> tuple[XaiAnalyzer, httpx.AsyncClient]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    az = XaiAnalyzer(DEFAULT_MODEL, api_key=api_key, base_url=base_url, client=client)
    az.retry_delays = (0, 0)
    return az, client


async def test_maps_indexes_clamps_score_and_uppercases_assets():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        results = [
            _result(1, 15, ["$btc", "eth"]),
            _result(0, -3, ["$sol"]),
            _result(9, 5, ["DOGE"]),  # out of range, dropped
        ]
        return httpx.Response(200, json=_body(results))

    az, client = _analyzer(handler)
    try:
        out = await az.analyze([_item("a"), _item("b")], ["旧标题"])
    finally:
        await client.aclose()

    assert seen["url"] == "http://xai.test/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    fmt = seen["body"]["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["name"] == "results"
    assert fmt["json_schema"]["strict"] is True
    assert out[0]["score"] == 0
    assert out[0]["assets"] == ["SOL"]
    assert out[0]["headline"] == "标题0"
    assert out[1]["score"] == 10
    assert out[1]["assets"] == ["BTC", "ETH"]


async def test_invalid_json_returns_nones_without_raising():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not-json"}}], "usage": {}})

    az, client = _analyzer(handler)
    try:
        out = await az.analyze([_item(), _item("tw:2")], [])
    finally:
        await client.aclose()
    assert out == [None, None]


async def test_retries_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "slow down"})
        return httpx.Response(200, json=_body([_result(0, 7, ["btc"])]))

    az, client = _analyzer(handler)
    try:
        out = await az.analyze([_item()], [])
    finally:
        await client.aclose()
    assert calls["n"] == 2
    assert out[0]["score"] == 7
    assert out[0]["assets"] == ["BTC"]


async def test_401_returns_nones_and_logs_invalid_key(caplog):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    caplog.set_level(logging.ERROR)
    az, client = _analyzer(handler)
    try:
        out = await az.analyze([_item(), _item("tw:2")], [])
    finally:
        await client.aclose()
    assert out == [None, None]
    assert calls["n"] == 1
    assert "XAI_API_KEY 无效" in caplog.text


async def test_hourly_budget_does_not_send_when_exceeded(tmp_path, caplog):
    from monitor.__main__ import Pipeline

    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json=_body([_result(0, 3, ["btc"])]))

    az, client = _analyzer(handler)
    store = Store(tmp_path / "budget.db")
    cfg = {"analysis": {"max_calls_per_hour": 1, "alert_min_score": 6}}
    pipe = Pipeline(cfg, store, az, object(), object(), object(), None)
    caplog.set_level(logging.WARNING, logger="monitor")
    try:
        await pipe._process([_item()])
        await pipe._process([_item("tw:2")])
        await pipe._process([_item("tw:3")])
    finally:
        await client.aclose()
    assert calls["n"] == 1
    assert caplog.text.count("每小时") == 1


def test_base_url_and_model_resolution(monkeypatch):
    from monitor.__main__ import build_analyzer

    monkeypatch.setenv("XAI_BASE_URL", "http://127.0.0.1:9/v1/")
    az = XaiAnalyzer("m", api_key="k")
    assert az.base_url == "http://127.0.0.1:9/v1"

    monkeypatch.setenv("XAI_API_KEY", "k")
    monkeypatch.setenv("XAI_MODEL", "grok-from-env")
    chosen = build_analyzer({"enabled": True, "provider": "xai", "model": "grok-from-config"}, None)
    assert chosen is not None
    assert chosen.provider == "xai"
    assert chosen.model == "grok-from-env"

    monkeypatch.delenv("XAI_MODEL", raising=False)
    chosen = build_analyzer({"enabled": True, "provider": "xai", "model": ""}, None)
    assert chosen.model == DEFAULT_MODEL

    monkeypatch.setenv("XAI_API_KEY", "still-set")
    assert build_analyzer({"enabled": False, "provider": "xai"}, None) is None


def test_missing_xai_key_warns_and_skips(monkeypatch, caplog):
    from monitor.__main__ import build_analyzer

    monkeypatch.delenv("XAI_API_KEY", raising=False)
    caplog.set_level(logging.WARNING)
    assert build_analyzer({"enabled": True, "provider": "xai"}, None) is None
    assert "XAI_API_KEY" in caplog.text


def test_claude_provider_still_builds(monkeypatch):
    from monitor.analyzer import Analyzer
    from monitor.__main__ import build_analyzer

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.delenv("CLAUDE_MODEL", raising=False)
    az = build_analyzer({"enabled": True, "provider": "claude", "model": "", "effort": "low"}, None)
    assert isinstance(az, Analyzer)
    assert az.provider == "claude"
    assert az.model == "claude-opus-5-5"


def test_query_items_left_joins_ai(tmp_path):
    from datetime import datetime, timedelta, timezone

    store = Store(tmp_path / "items.db")
    older = _item("old")
    older.published_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    newer = _item("new", text="no analysis yet")
    newer.published_at = datetime.now(timezone.utc)
    store.save_item(older)
    store.save_item(newer)
    assert store.query_items()[0]["ai"] is None
    full = _result(0, 9, ["BTC"])
    full["score"] = 9
    store.log_analysis(older.uid, older.source, older.text, older.url, 9, True, full)
    rows = {r["uid"]: r for r in store.query_items()}
    assert rows["new"]["ai"] is None
    ai = rows["old"]["ai"]
    assert ai["score"] == 9
    assert ai["assets"] == ["BTC"]
    assert ai["headline"] == "标题0"
    assert "horizon" not in ai
    assert "index" not in ai


async def test_status_says_analysis_is_off_unless_started(tmp_path):
    off = WebServer(Store(tmp_path / "off.db"), [], "127.0.0.1", 9, None)
    on = WebServer(Store(tmp_path / "on.db"), [], "127.0.0.1", 9, None, analysis=True)
    off_body = json.loads((await off.status(None)).body)
    on_body = json.loads((await on.status(None)).body)
    assert off_body["analysis"] is False
    assert on_body["analysis"] is True


def test_sse_keeps_plain_data_and_names_analysis(tmp_path):
    web = WebServer(Store(tmp_path / "web.db"), [], "127.0.0.1", 9, None)
    q: asyncio.Queue[str] = asyncio.Queue()
    web.clients.add(q)
    it = _item("u 1", kind="news")
    web.broadcast(it)
    frame = q.get_nowait()
    assert frame.startswith("data: ")
    assert not frame.startswith("event:")
    assert json.loads(frame.removeprefix("data: ").strip())["uid"] == "u 1"

    web.broadcast_analysis("u 1", _result(0, 8, ["ETH"]) | {"direction": "利空", "is_duplicate": True, "score": 8})
    named = q.get_nowait()
    assert named.startswith("event: analysis\ndata: ")
    payload = json.loads(named.split("data: ", 1)[1])
    assert payload == {
        "uid": "u 1",
        "ai": {
            "score": 8,
            "direction": "利空",
            "category": "上币",
            "headline": "标题0",
            "analysis": "影响逻辑",
            "risk": "需核实",
            "assets": ["ETH"],
            "is_duplicate": True,
        },
    }


async def test_dispatch_filters_kinds_and_does_not_wait_for_ai(tmp_path):
    from monitor.__main__ import Pipeline

    events: list[str] = []

    class Slow:
        provider = "xai"
        model = "m"

        async def analyze(self, items, headlines):
            events.append("ai")
            await asyncio.sleep(0.05)
            return [None] * len(items)

    class Raw:
        def push(self, text: str) -> None:
            events.append("push")

    class Web:
        def broadcast(self, it: Item) -> None:
            events.append("web")

        def broadcast_analysis(self, uid: str, result: dict) -> None:
            events.append("analysis")

    store = Store(tmp_path / "dispatch.db")
    cfg = {"analysis": {"kinds": ["tweet"], "alert_min_score": 6}, "raw_feed": {"enabled": True, "kinds": ["tweet", "news"]}}
    pipe = Pipeline(cfg, store, Slow(), object(), Raw(), object(), Web())
    inbox: asyncio.Queue[Item] = asyncio.Queue()
    ai_queue: asyncio.Queue[Item] = asyncio.Queue()
    task = asyncio.create_task(pipe.dispatch(inbox, ai_queue))
    try:
        news = _item("n", kind="news")
        news.extra["fresh"] = True
        tweet = _item("t", kind="tweet")
        tweet.extra["fresh"] = True
        await inbox.put(news)
        await inbox.put(tweet)
        got = await asyncio.wait_for(ai_queue.get(), 1)
        await asyncio.sleep(0.05)
        assert got.uid == "t"
        assert ai_queue.empty()
        assert events == ["web", "push", "web", "push"]
        assert "ai" not in events
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
