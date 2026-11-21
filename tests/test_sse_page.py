"""Browser check against a real local WebServer and SQLite file.

Cards labeled 本地验收样本 are injected fixtures, not a live external source.
Rows older than Store.prune's 14-day fetched window are outside this check.
"""
from __future__ import annotations

import asyncio
import base64
import os
import shutil
import signal
import socket
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from aiohttp import ClientSession, web

from monitor.models import Item
from monitor.store import Store
from monitor.web import WebServer

MEDIA = os.environ.get("SSE_MEDIA_DIR", "")


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0

    async def call(self, method: str, params: dict | None = None) -> dict:
        self.n += 1
        mid = self.n
        await self.ws.send_json({"id": mid, "method": method, "params": params or {}})
        while True:
            msg = await self.ws.receive_json()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}


def chrome_available() -> bool:
    return shutil.which("google-chrome") is not None


async def launch(url: str):
    port = free_port()
    profile = Path(f"/tmp/sse-page-chrome-{port}")
    proc = subprocess.Popen(
        [
            "google-chrome",
            "--headless=new",
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--lang=zh-CN",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--window-size=1280,900",
            url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    session = ClientSession()
    page = None
    try:
        for _ in range(80):
            try:
                async with session.get(f"http://127.0.0.1:{port}/json") as resp:
                    tabs = await resp.json()
                page = next((t for t in tabs if t.get("type") == "page"), None)
                if page and page.get("webSocketDebuggerUrl"):
                    break
            except Exception:
                page = None
            await asyncio.sleep(0.1)
        if not page:
            raise RuntimeError("chrome did not expose a page target")
        ws = await session.ws_connect(page["webSocketDebuggerUrl"])
        return proc, session, CDP(ws)
    except Exception:
        await session.close()
        os.killpg(proc.pid, signal.SIGKILL)
        raise


async def stop_chrome(proc, session) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await session.close()


STATE_JS = """(() => {
  const empty = document.querySelector('#empty');
  const err = document.querySelector('#loadError');
  const errText = document.querySelector('#loadErrorText');
  const live = document.querySelector('#liveText');
  const more = document.querySelector('#more');
  return {
    ready: document.readyState,
    emptyHidden: empty ? !!empty.hidden : null,
    emptyText: empty ? empty.textContent.trim() : '',
    errHidden: err ? !!err.hidden : null,
    errText: errText ? errText.textContent.trim() : '',
    live: live ? live.textContent.trim() : '',
    moreHidden: more ? getComputedStyle(more).display === 'none' : null,
    uids: [...document.querySelectorAll('[data-uid]')].map(el => el.dataset.uid),
    allCount: (document.querySelector('[data-n=""]') || {}).textContent || '',
    newsCount: (document.querySelector('[data-n="news"]') || {}).textContent || '',
  };
})()"""


async def page_state(cdp: CDP) -> dict:
    result = await cdp.call("Runtime.evaluate", {"expression": STATE_JS, "returnByValue": True})
    return (result.get("result") or {}).get("value") or {}


async def wait_for(cdp: CDP, pred, timeout: float = 8) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last = None
    while loop.time() < deadline:
        last = await page_state(cdp)
        if last and pred(last):
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(last)


async def snap(cdp: CDP, name: str) -> None:
    if not MEDIA:
        return
    dest = Path(MEDIA)
    dest.mkdir(parents=True, exist_ok=True)
    result = await cdp.call("Page.captureScreenshot", {"format": "png"})
    path = dest / name
    path.write_bytes(base64.b64decode(result["data"]))
    assert path.stat().st_size > 1000


def fixture(uid: str, text: str, skew: float = 0) -> Item:
    return Item(
        uid=uid,
        kind="news",
        source="本地验收样本",
        text=text,
        published_at=datetime.now(timezone.utc) + timedelta(seconds=skew),
        extra={"note": "非外部数据源"},
    )


def test_empty_sqlite_shows_empty_not_a_failure(tmp_path: Path) -> None:
    if not chrome_available():
        pytest.skip("google-chrome is not installed")
    asyncio.run(_empty_page(tmp_path))


async def _empty_page(tmp_path: Path) -> None:
    store = Store(tmp_path / "empty.db")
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
    proc = session = None
    try:
        async with ClientSession() as http:
            resp = await http.get(f"http://127.0.0.1:{port}/api/items")
            assert resp.status == 200
            payload = await resp.json()
            assert payload["items"] == []
            assert payload["today"] == {}
        proc, session, cdp = await launch(f"http://127.0.0.1:{port}/")
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")
        empty = await wait_for(
            cdp,
            lambda s: s["uids"] == [] and s["emptyHidden"] is False and "还没有快讯" in s["emptyText"] and s["errHidden"] is True and s["allCount"] == "" and s["live"] == "监控运行中",
        )
        assert "历史加载失败" not in empty["emptyText"]
        await snap(cdp, "sse-empty-sqlite.png")
    finally:
        if proc is not None and session is not None:
            await stop_chrome(proc, session)
        await runner.cleanup()


def test_page_recovers_history_and_separates_failure_from_empty(tmp_path: Path) -> None:
    if not chrome_available():
        pytest.skip("google-chrome is not installed")
    asyncio.run(_page(tmp_path))


async def _page(tmp_path: Path) -> None:
    store = Store(tmp_path / "page.db")
    saved = fixture("fixture:saved", "接口失败时不该显示暂无消息，重试后应出现这条")
    store.save_item(saved)
    gate = {"fail": False}
    server = WebServer(store, [], "127.0.0.1", 0, None)

    async def items(request: web.Request) -> web.Response:
        if gate["fail"]:
            return web.json_response({"error": "sqlite busy"}, status=503)
        return await server.items(request)

    app = web.Application(middlewares=[server.auth])
    app.router.add_get("/", server.index)
    app.router.add_get("/api/items", items)
    app.router.add_get("/api/status", server.status)
    app.router.add_get("/api/stream", server.stream)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    proc = session = cdp = None
    try:
        proc, session, cdp = await launch(f"http://127.0.0.1:{port}/")
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")

        shown = await wait_for(
            cdp,
            lambda s: s["uids"] == ["fixture:saved"] and s["errHidden"] is True and s["emptyHidden"] is True and s["allCount"] == "1" and s["newsCount"] == "1",
        )
        assert shown["live"] in ("监控运行中", "连接中")

        gate["fail"] = True
        await cdp.call("Runtime.evaluate", {"expression": "document.querySelector('#tabs .tab.on').click()"})
        kept = await wait_for(
            cdp,
            lambda s: s["errHidden"] is False and "HTTP 503" in s["errText"] and "sqlite busy" in s["errText"] and s["uids"] == ["fixture:saved"] and s["emptyHidden"] is True and s["allCount"] == "1",
        )
        assert "暂无消息" not in kept["errText"]
        await snap(cdp, "sse-503-keeps-list.png")

        gate["fail"] = False
        await cdp.call("Runtime.evaluate", {"expression": "document.querySelector('#retryItems').click()"})
        retried = await wait_for(
            cdp,
            lambda s: s["uids"] == ["fixture:saved"] and s["errHidden"] is True and s["emptyHidden"] is True and s["allCount"] == "1",
        )
        await snap(cdp, "sse-503-retry-same-uid.png")
        assert retried["live"] in ("监控运行中", "连接中", "已断开，正在重连")

        await cdp.call("Page.reload", {"ignoreCache": True})
        refreshed = await wait_for(cdp, lambda s: s["uids"] == ["fixture:saved"] and s["live"] == "监控运行中" and s["errHidden"] is True)
        await snap(cdp, "sse-after-refresh.png")
        assert refreshed["uids"].count("fixture:saved") == 1

        caught = fixture("fixture:catchup", "队列溢出后重连应从 SQLite 把这条画回来", skew=5)
        store.save_item(caught)
        await wait_for(cdp, lambda s: s["live"] == "监控运行中" and len(server.clients) >= 1)
        # A reloaded page can leave the previous socket in the set until the
        # next write. Fill every current client so the visible one is dropped.
        stuck = list(server.clients)
        assert stuck
        for q in stuck:
            for _ in range(1000):
                q.put_nowait("stale")
        server.broadcast(caught)
        assert all(q not in server.clients for q in stuck)
        disconnected = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 4
        while loop.time() < deadline:
            cur = await page_state(cdp)
            if cur.get("live") == "已断开，正在重连":
                disconnected = cur
                await snap(cdp, "sse-after-overflow-disconnected.png")
                break
            await asyncio.sleep(0.03)
        assert disconnected is not None, await page_state(cdp)

        caught_up = await wait_for(
            cdp,
            lambda s: s["live"] == "监控运行中" and s["uids"].count("fixture:saved") == 1 and s["uids"].count("fixture:catchup") == 1 and s["errHidden"] is True and s["allCount"] == "2" and s["newsCount"] == "2",
            timeout=8,
        )
        await snap(cdp, "sse-counts-match.png")
        assert caught_up["emptyHidden"] is True

        async with ClientSession() as http:
            payload = await (await http.get(f"http://127.0.0.1:{port}/api/items")).json()
        rows = payload["items"]
        assert [r["uid"] for r in rows].count("fixture:saved") == 1
        assert [r["uid"] for r in rows].count("fixture:catchup") == 1
        assert payload["today"] == {"news": 2}

        await cdp.call("Network.enable")
        await cdp.call(
            "Network.emulateNetworkConditions",
            {"offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0},
        )
        await cdp.call("Runtime.evaluate", {"expression": "document.querySelector('#tabs .tab').click()"})
        offline = await wait_for(
            cdp,
            lambda s: s["errHidden"] is False and "网络错误" in s["errText"] and s["emptyHidden"] is True and "fixture:catchup" in s["uids"],
        )
        assert "暂无消息" not in offline["errText"]
        await snap(cdp, "sse-after-network-failure.png")
        await cdp.call(
            "Network.emulateNetworkConditions",
            {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1},
        )
        await cdp.call("Runtime.evaluate", {"expression": "document.querySelector('#retryItems').click()"})
        back = await wait_for(
            cdp,
            lambda s: s["errHidden"] is True and s["uids"].count("fixture:saved") == 1 and s["uids"].count("fixture:catchup") == 1,
        )
        assert back["emptyHidden"] is True
        await snap(cdp, "sse-after-network-retry.png")
    finally:
        if proc is not None and session is not None:
            await stop_chrome(proc, session)
        await runner.cleanup()
