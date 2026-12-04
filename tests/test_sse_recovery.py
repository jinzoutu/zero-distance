"""A full SSE queue must not stay live while a saved uid is dropped.

History lives in SQLite. ``Store.prune`` deletes rows whose ``fetched`` time is
older than 14 days; inside that window a uid is stored once and remains
readable after the live socket is dropped. This file does not change that
boundary.
"""
from __future__ import annotations

import asyncio
import sys
import time
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiohttp import ClientSession, web

from monitor.models import Item
from monitor.store import Store
from monitor.web import WebServer

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_SOURCE = "本地验收样本"
FIXTURE_NOTE = "非外部数据源"


def fixture_item(uid: str, text: str = "这条只存在于本地 SQLite，不是外部数据源") -> Item:
    return Item(
        uid=uid,
        kind="news",
        source=FIXTURE_SOURCE,
        text=text,
        published_at=datetime.now(timezone.utc),
        extra={"note": FIXTURE_NOTE},
    )


async def serve(store: Store) -> tuple[WebServer, web.AppRunner, int]:
    server = WebServer(store, [], "127.0.0.1", 0, None)
    app = web.Application(middlewares=[server.auth])
    app.router.add_get("/", server.index)
    app.router.add_get("/api/items", server.items)
    app.router.add_get("/api/status", server.status)
    app.router.add_get("/api/stream", server.stream)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return server, runner, port


def test_broadcast_keeps_a_client_that_still_has_room(tmp_path: Path) -> None:
    async def body() -> None:
        server = WebServer(Store(tmp_path / "room.db"), [], "127.0.0.1", 0, None)
        q: asyncio.Queue = asyncio.Queue()
        server.clients.add(q)
        item = fixture_item("fixture:room")
        server.broadcast(item)
        assert q in server.clients
        assert item.uid in q.get_nowait()

    asyncio.run(body())


def test_full_queue_is_removed_and_not_left_live(tmp_path: Path) -> None:
    async def body() -> None:
        store = Store(tmp_path / "full.db")
        server = WebServer(store, [], "127.0.0.1", 0, None)
        q: asyncio.Queue = asyncio.Queue()
        server.clients.add(q)
        for _ in range(1000):
            q.put_nowait("stale")
        item = fixture_item("fixture:full")
        store.save_item(item)
        server.broadcast(item)

        assert q not in server.clients
        # The stuck client must not keep a normal item frame as its next message.
        leftover = []
        while not q.empty():
            leftover.append(q.get_nowait())
        assert all(item.uid not in str(frame) for frame in leftover)
        assert store.query_items()[0]["uid"] == item.uid

    asyncio.run(body())


def test_overflow_does_not_starve_a_healthy_client(tmp_path: Path) -> None:
    async def body() -> None:
        server = WebServer(Store(tmp_path / "two.db"), [], "127.0.0.1", 0, None)
        stuck: asyncio.Queue = asyncio.Queue()
        healthy: asyncio.Queue = asyncio.Queue()
        server.clients.add(stuck)
        server.clients.add(healthy)
        for _ in range(1000):
            stuck.put_nowait("stale")
        item = fixture_item("fixture:fanout")
        server.broadcast(item)
        assert stuck not in server.clients
        assert healthy in server.clients
        assert item.uid in healthy.get_nowait()

    asyncio.run(body())


def test_overflow_closes_the_sse_socket_and_keeps_the_row(tmp_path: Path) -> None:
    async def body() -> None:
        store = Store(tmp_path / "sse.db")
        item = fixture_item("fixture:sse", "溢出后这条仍应从 /api/items 读回")
        store.save_item(item)
        server, runner, port = await serve(store)
        try:
            async with ClientSession() as session:
                resp = await session.get(f"http://127.0.0.1:{port}/api/stream")
                prelude = b""
                while b"\n\n" not in prelude:
                    prelude += await asyncio.wait_for(resp.content.read(64), 2)
                assert b"retry:" in prelude
                for _ in range(50):
                    if server.clients:
                        break
                    await asyncio.sleep(0.01)
                assert len(server.clients) == 1
                q = next(iter(server.clients))
                for _ in range(1000):
                    q.put_nowait("stale")
                server.broadcast(item)
                assert q not in server.clients
                rest = await asyncio.wait_for(resp.content.read(), 2)
                assert b"event: gap" in rest
                assert b"queue_overflow" in rest
                payload = await (await session.get(f"http://127.0.0.1:{port}/api/items")).json()
                rows = payload["items"]
                assert [r["uid"] for r in rows].count(item.uid) == 1
                assert payload["today"].get("news") == 1
        finally:
            await runner.cleanup()

    asyncio.run(body())


def test_empty_sqlite_items_is_a_successful_zero_row_snapshot(tmp_path: Path) -> None:
    async def body() -> None:
        _server, runner, port = await serve(Store(tmp_path / "empty.db"))
        try:
            async with ClientSession() as session:
                resp = await session.get(f"http://127.0.0.1:{port}/api/items")
                assert resp.status == 200
                payload = await resp.json()
                assert payload["items"] == []
                assert payload["today"] == {}
        finally:
            await runner.cleanup()

    asyncio.run(body())


def test_items_today_matches_the_rows_just_read(tmp_path: Path) -> None:
    async def body() -> None:
        store = Store(tmp_path / "today.db")
        store.save_item(fixture_item("fixture:a", "第一条"))
        store.save_item(fixture_item("fixture:b", "第二条"))
        _server, runner, port = await serve(store)
        try:
            async with ClientSession() as session:
                resp = await session.get(f"http://127.0.0.1:{port}/api/items")
                assert resp.status == 200
                payload = await resp.json()
                assert sorted(r["uid"] for r in payload["items"]) == ["fixture:a", "fixture:b"]
                assert payload["today"] == {"news": 2}
        finally:
            await runner.cleanup()

    asyncio.run(body())


def test_uid_is_unique_inside_the_14_day_window(tmp_path: Path) -> None:
    store = Store(tmp_path / "window.db")
    item = fixture_item("fixture:dedup")
    store.save_item(item)
    store.save_item(item)
    assert [r["uid"] for r in store.query_items()].count(item.uid) == 1

    recent = fixture_item("fixture:day-13")
    expired = fixture_item("fixture:day-15")
    store.save_item(recent)
    store.save_item(expired)
    now = time.time()
    store.db.execute("UPDATE items SET fetched=? WHERE uid=?", (now - 13 * 86400, recent.uid))
    store.db.execute("UPDATE items SET fetched=? WHERE uid=?", (now - 15 * 86400, expired.uid))
    store.db.commit()
    store.prune()  # existing boundary: fetched older than 14 days is deleted
    uids = {r["uid"] for r in store.query_items(limit=200)}
    assert recent.uid in uids
    assert expired.uid not in uids
    assert item.uid in uids


def test_dispatch_saves_then_web_then_bot_without_awaiting_a_model(tmp_path: Path) -> None:
    try:
        import anthropic  # noqa: F401
    except ImportError:
        sys.modules.setdefault("anthropic", types.ModuleType("anthropic"))
    from monitor.__main__ import Pipeline

    order: list[str] = []
    store = Store(tmp_path / "order.db")
    real_save = store.save_item

    def save(it: Item) -> None:
        order.append("save")
        real_save(it)

    store.save_item = save  # type: ignore[method-assign]

    class Web:
        def broadcast(self, it: Item) -> None:
            order.append("web")

    class Bot:
        def push(self, text: str) -> None:
            order.append("bot")

    class Analyzer:
        def __init__(self) -> None:
            self.called = False

        async def analyze(self, *args: object, **kwargs: object) -> None:
            self.called = True
            await asyncio.sleep(30)

    async def body() -> None:
        analyzer = Analyzer()
        pipe = Pipeline({}, store, analyzer, None, Bot(), None, Web())
        inbox: asyncio.Queue = asyncio.Queue()
        ai_queue: asyncio.Queue = asyncio.Queue()
        item = fixture_item("fixture:order")
        item.extra["fresh"] = True
        await inbox.put(item)
        task = asyncio.create_task(pipe.dispatch(inbox, ai_queue))
        queued = await asyncio.wait_for(ai_queue.get(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert queued.uid == item.uid
        assert order == ["save", "web", "bot"]
        assert analyzer.called is False
        assert store.query_items()[0]["uid"] == item.uid

    asyncio.run(body())


def test_analysis_stays_disabled() -> None:
    import yaml

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["analysis"]["enabled"] is False


def test_webserver_accepts_production_analysis_keyword(tmp_path: Path) -> None:
    """Production __main__.py keeps calling WebServer(..., analysis=analyzer is not None)."""
    import inspect

    param = inspect.signature(WebServer.__init__).parameters["analysis"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY
    assert param.default is False

    async def body() -> None:
        store = Store(tmp_path / "kw.db")
        off = WebServer(store, [], "127.0.0.1", 0, None, analysis=False)
        plain = WebServer(store, [], "127.0.0.1", 0, None)
        on = WebServer(store, [], "127.0.0.1", 0, None, analysis=True)
        assert off.analysis is False
        assert plain.analysis is False
        assert on.analysis is True

        q: asyncio.Queue = asyncio.Queue()
        off.clients.add(q)
        for _ in range(1000):
            q.put_nowait("stale")
        item = fixture_item("fixture:analysis-off")
        off.broadcast(item)
        assert q not in off.clients

        _server, runner, port = await serve(store)
        try:
            async with ClientSession() as session:
                status = await (await session.get(f"http://127.0.0.1:{port}/api/status")).json()
            assert status["analysis"] is False
        finally:
            await runner.cleanup()

        server_on, runner_on, port_on = await _serve_with_analysis(store, True)
        try:
            async with ClientSession() as session:
                status_on = await (await session.get(f"http://127.0.0.1:{port_on}/api/status")).json()
            assert status_on["analysis"] is True
        finally:
            await runner_on.cleanup()

    asyncio.run(body())


async def _serve_with_analysis(store: Store, analysis: bool) -> tuple[WebServer, web.AppRunner, int]:
    server = WebServer(store, [], "127.0.0.1", 0, None, analysis=analysis)
    app = web.Application(middlewares=[server.auth])
    app.router.add_get("/api/status", server.status)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return server, runner, port


def test_page_separates_empty_history_from_load_failure() -> None:
    """The React feed shows a load failure with a retry button, an empty list as empty,
    and reconnects plus reloads history when the server sends a gap event."""
    feed = (ROOT / "web" / "src" / "components" / "Feed.tsx").read_text(encoding="utf-8")
    assert "加载失败" in feed and "重试" in feed
    assert "暂无消息" in feed
    stream = (ROOT / "web" / "src" / "hooks" / "useLiveStream.ts").read_text(encoding="utf-8")
    assert "addEventListener('gap'" in stream
    api = (ROOT / "web" / "src" / "api.ts").read_text(encoding="utf-8")
    assert "today" in api
