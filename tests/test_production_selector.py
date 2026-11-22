"""Production entry plus the official-reader selector. Offline only.

The patched file keeps the local xAI startup path. With no twitter.provider,
a configured official bearer must not create an api.x.com request.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import httpx
import pytest

from monitor.models import Item
from monitor.sources.twitter import TwitterSearch
from monitor.store import Store

ROOT = Path(__file__).resolve().parents[1]
PATCHED = ROOT / "tests" / "fixtures" / "production_main_patched.py"
FIXTURE_BEARER = "unit-test-bearer"
FIXTURE_THIRD_PARTY = "unit-test-third-party-key"
FIXTURE_XAI = "unit-test-xai-key"


def _load():
    sys.modules.setdefault("anthropic", types.ModuleType("anthropic"))
    stub = types.ModuleType("monitor.analyzer_xai")
    stub.DEFAULT_MODEL = "grok-fixture"
    stub.XaiAnalyzer = type("XaiAnalyzer", (), {})
    sys.modules["monitor.analyzer_xai"] = stub
    spec = importlib.util.spec_from_file_location("monitor.production_entry_patched", PATCHED)
    module = importlib.util.module_from_spec(spec)
    sys.modules["monitor.production_entry_patched"] = module
    spec.loader.exec_module(module)
    return module


def test_patched_entry_keeps_local_startup_and_defaults_to_third_party(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    text = PATCHED.read_text(encoding="utf-8")
    tree = ast.parse(text)
    assert "build_twitter_sources" not in text
    assert "api.x.com" not in text
    assert "binance_listings" in text
    assert "broadcast_analysis" in text
    assert "analysis=analyzer is not None" in text
    dispatch = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == "dispatch")
    body = ast.get_source_segment(text, dispatch)
    assert body.index("save_item") < body.index("broadcast") < body.index("raw_tg.push")

    monkeypatch.setenv("TWITTERAPI_IO_KEY", FIXTURE_THIRD_PARTY)
    monkeypatch.setenv("X_API_BEARER_TOKEN", FIXTURE_BEARER)
    monkeypatch.setenv("XAI_API_KEY", FIXTURE_XAI)
    hosts: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        assert request.headers.get("X-API-Key") == FIXTURE_THIRD_PARTY
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"tweets": []})

    module = _load()
    assert module.build_analyzer({"enabled": False, "provider": "xai"}, None) is None

    async def body() -> None:
        cfg = {
            "twitter": {"enabled": True, "accounts": ["alice"], "exclude_replies": True},
            "news": {"feeds": []},
            "exchanges": {"binance": False, "okx": False, "bybit": False},
            "analysis": {"enabled": False, "provider": "xai"},
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            sources = module.build_sources(cfg, http, Store(tmp_path / "prod.db"))
            assert sources and all(isinstance(s, TwitterSearch) for s in sources)
            for source in sources:
                await source.poll()
        assert hosts
        assert set(hosts) == {"api.twitterapi.io"}

        order: list[str] = []
        store = Store(tmp_path / "order.db")
        real_save = store.save_item

        def save(item: Item) -> None:
            order.append("save")
            real_save(item)

        store.save_item = save  # type: ignore[method-assign]

        class Web:
            def broadcast(self, item: Item) -> None:
                order.append("web")

        class Bot:
            def push(self, text: str) -> None:
                order.append("bot")

        pipe = module.Pipeline({}, store, None, None, Bot(), None, Web())
        inbox: asyncio.Queue = asyncio.Queue()
        ai_queue: asyncio.Queue = asyncio.Queue()
        item = Item(uid="tw:fixture", kind="tweet", source="@alice", text="本地夹具")
        item.extra["fresh"] = True
        await inbox.put(item)
        task = asyncio.create_task(pipe.dispatch(inbox, ai_queue))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert order == ["save", "web", "bot"]
        assert ai_queue.empty()

    caplog.set_level("DEBUG")
    asyncio.run(body())
    assert FIXTURE_BEARER not in caplog.text
    assert FIXTURE_XAI not in caplog.text
    assert FIXTURE_THIRD_PARTY not in caplog.text
