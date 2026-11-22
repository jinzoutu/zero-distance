"""Wide detail must stay readable. The gray scrim is the app's #scrim, not an extension.

Fixtures are labeled 本地验收样本. This does not call a paid or keyed API.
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

PROBE = """(() => {
  const detail = document.querySelector('#detail');
  const title = detail && detail.querySelector('.d-title');
  const scrim = document.querySelector('#scrim');
  const side = document.querySelector('.sidebar');
  function hit(el) {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const x = Math.min(window.innerWidth - 2, Math.max(2, r.left + Math.min(r.width / 2, 40)));
    const y = Math.min(window.innerHeight - 2, Math.max(2, r.top + Math.min(r.height / 2, 16)));
    const node = document.elementFromPoint(x, y);
    return {
      x, y,
      id: node && node.id,
      cls: node && String(node.className).slice(0, 80),
      inDetail: !!(node && node.closest && node.closest('#detail')),
      isScrim: !!(node && (node.id === 'scrim' || (node.closest && node.closest('#scrim')))),
    };
  }
  const cs = scrim ? getComputedStyle(scrim) : null;
  const back = document.querySelector('#dBack');
  return {
    open: document.body.classList.contains('detail-open'),
    selected: document.querySelector('.row.sel') && document.querySelector('.row.sel').dataset.uid,
    scrimDisplay: cs && cs.display,
    scrimZ: cs && cs.zIndex,
    scrimPos: cs && cs.position,
    scrimBg: cs && cs.backgroundColor,
    title: hit(title),
    side: hit(side),
    back: hit(back),
    detailText: title ? title.textContent.trim() : '',
  };
})()"""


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
    proc = subprocess.Popen(
        [
            "google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu",
            "--disable-dev-shm-usage", "--lang=zh-CN",
            "--window-size=1440,900",
            f"--remote-debugging-port={port}",
            f"--user-data-dir=/tmp/detail-scrim-chrome-{port}",
            url,
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    session = ClientSession()
    try:
        page = None
        for _ in range(80):
            try:
                async with session.get(f"http://127.0.0.1:{port}/json") as resp:
                    tabs = await resp.json()
                page = next((t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                if page:
                    break
            except Exception:
                await asyncio.sleep(0.1)
        if not page:
            raise RuntimeError("chrome page missing")
        cdp = CDP(await session.ws_connect(page["webSocketDebuggerUrl"]))
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")
        return proc, session, cdp
    except Exception:
        await session.close()
        os_kill(proc)
        raise


def os_kill(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


async def stop(proc, session) -> None:
    os_kill(proc)
    await session.close()


async def viewport(cdp: CDP, width: int, height: int) -> None:
    await cdp.call("Emulation.setDeviceMetricsOverride", {
        "width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 500,
    })


async def evaluate(cdp: CDP, expression: str):
    result = await cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
    return (result.get("result") or {}).get("value")


async def probe(cdp: CDP) -> dict:
    return await evaluate(cdp, PROBE) or {}


async def wait_rows(cdp: CDP) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 8
    last = None
    while loop.time() < deadline:
        last = await evaluate(cdp, "document.querySelectorAll('#feed .row').length")
        if last and last >= 2:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(last)


async def click_row(cdp: CDP, index: int) -> None:
    await evaluate(cdp, f"document.querySelectorAll('#feed .row')[{index}].click()")
    await asyncio.sleep(0.15)


async def shot(cdp: CDP, name: str) -> None:
    if not MEDIA:
        return
    dest = Path(MEDIA)
    dest.mkdir(parents=True, exist_ok=True)
    result = await cdp.call("Page.captureScreenshot", {"format": "png"})
    (dest / name).write_bytes(base64.b64decode(result["data"]))


def item(uid: str, text: str, skew: int) -> Item:
    return Item(
        uid=uid, kind="news", source="本地验收样本", text=text,
        published_at=datetime.now(timezone.utc) + timedelta(seconds=skew),
        extra={"note": "非外部数据源"},
    )


def test_detail_is_not_under_the_app_scrim(tmp_path: Path) -> None:
    if not chrome_available():
        pytest.skip("google-chrome is not installed")
    asyncio.run(_run(tmp_path))


async def _run(tmp_path: Path) -> None:
    store = Store(tmp_path / "detail.db")
    store.save_item(item("fixture:detail-a", "本地样本甲，点开后详情标题必须能点到", 5))
    store.save_item(item("fixture:detail-b", "本地样本乙，用来切换下一条", 0))
    server = WebServer(store, [], "127.0.0.1", 0, None, analysis=False)
    app = web.Application(middlewares=[server.auth])
    app.router.add_get("/", server.index)
    app.router.add_get("/api/items", server.items)
    app.router.add_get("/api/status", server.status)
    app.router.add_get("/api/stream", server.stream)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/"
    proc = session = None
    try:
        proc, session, cdp = await launch(url)
        await viewport(cdp, 1440, 900)
        await wait_rows(cdp)
        await click_row(cdp, 0)
        wide = await probe(cdp)
        await shot(cdp, "sse-detail-wide-after.png")
        assert wide["open"] is True
        assert wide["scrimDisplay"] == "none", wide
        assert wide["title"]["inDetail"] is True, wide
        assert wide["title"]["isScrim"] is False, wide
        assert wide["side"]["isScrim"] is False, wide
        first = wide["selected"]
        await evaluate(cdp, "document.querySelector('#dNext').click()")
        await asyncio.sleep(0.1)
        switched = await probe(cdp)
        assert switched["selected"] != first and switched["title"]["inDetail"] is True, switched
        await evaluate(cdp, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        await asyncio.sleep(0.1)
        assert (await probe(cdp))["open"] is False

        await viewport(cdp, 900, 800)
        await click_row(cdp, 0)
        tablet = await probe(cdp)
        await shot(cdp, "sse-detail-tablet-after.png")
        assert tablet["title"]["inDetail"] is True and tablet["title"]["isScrim"] is False, tablet
        await evaluate(cdp, "document.querySelector('#dBack').focus(); document.querySelector('#dBack').click()")
        await asyncio.sleep(0.1)
        assert (await probe(cdp))["open"] is False

        await viewport(cdp, 390, 844)
        await click_row(cdp, 0)
        phone = await probe(cdp)
        await shot(cdp, "sse-detail-narrow-after.png")
        assert phone["open"] is True
        assert phone["scrimDisplay"] == "block", phone
        assert phone["title"]["inDetail"] is True and phone["title"]["isScrim"] is False, phone
        assert phone["back"]["inDetail"] is True, phone
        await evaluate(cdp, "document.querySelector('#scrim').click()")
        await asyncio.sleep(0.1)
        assert (await probe(cdp))["open"] is False
        await click_row(cdp, 0)
        await evaluate(cdp, "document.querySelector('#btnMenu').click()")
        await asyncio.sleep(0.15)
        nav = await probe(cdp)
        await shot(cdp, "sse-detail-nav-open-after.png")
        assert await evaluate(cdp, "document.body.classList.contains('nav-open')") is True
        assert nav["open"] is True
        assert nav["title"]["inDetail"] is True and nav["title"]["isScrim"] is False, nav
        await evaluate(cdp, "document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        await asyncio.sleep(0.1)
        assert (await probe(cdp))["open"] is False

        await viewport(cdp, 1440, 900)
        await asyncio.sleep(0.2)
        await click_row(cdp, 0)
        again = await probe(cdp)
        assert again["scrimDisplay"] == "none" and again["title"]["inDetail"] is True, again
        await evaluate(cdp, "document.body.classList.add('nav-open')")
        await asyncio.sleep(0.1)
        desk_nav = await probe(cdp)
        await shot(cdp, "sse-detail-desktop-nav-open-after.png")
        assert desk_nav["title"]["inDetail"] is True and desk_nav["title"]["isScrim"] is False, desk_nav
    finally:
        if proc is not None and session is not None:
            await stop(proc, session)
        await runner.cleanup()
