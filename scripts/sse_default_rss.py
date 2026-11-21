"""Default poll → dispatch → SQLite → SSE → refresh for one public feed.

Uses config.yaml max_item_age_minutes and Source.run's own fresh flag.
Does not assign fresh and does not change the production threshold.

Run from anywhere:

    python3 scripts/sse_default_rss.py

Screenshots from a new run are written to artifacts/ in the repo root.
The SQLite file and Chrome profile stay in the system temp directory.
"""
from __future__ import annotations

import asyncio
import base64
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import yaml
from aiohttp import ClientSession, web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    import anthropic  # noqa: F401
except ImportError:
    import types

    sys.modules.setdefault("anthropic", types.ModuleType("anthropic"))

from monitor.__main__ import Pipeline  # noqa: E402
from monitor.sources.rss import RssFeed  # noqa: E402
from monitor.store import Store  # noqa: E402
from monitor.web import WebServer  # noqa: E402

MEDIA = ROOT / "artifacts"
DB = Path("/tmp/sse-default-rss.db")
WAIT_S = 240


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

    async def call(self, method, params=None):
        self.n += 1
        mid = self.n
        await self.ws.send_json({"id": mid, "method": method, "params": params or {}})
        while True:
            msg = await self.ws.receive_json()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}


async def main() -> int:
    MEDIA.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(str(DB) + suffix).unlink(missing_ok=True)
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    max_age = float(cfg["max_item_age_minutes"]) * 60
    news = cfg["news"]
    chosen = next(f for f in news["feeds"] if f["name"] == "PANews")
    interval = float(chosen.get("interval_seconds", news["interval_seconds"]))
    print(f"max_item_age_minutes={cfg['max_item_age_minutes']} interval_seconds={interval} feed={chosen['url']}", flush=True)
    store = Store(DB)
    broadcasts: list[dict] = []

    async with httpx.AsyncClient(http2=False, follow_redirects=True) as http:
        feed = RssFeed(http, store, chosen["name"], chosen["url"], interval, chosen.get("note", ""))
        server = WebServer(store, [feed], "127.0.0.1", 0, None)

        def broadcast(it):
            broadcasts.append(
                {
                    "uid": it.uid,
                    "fresh": it.extra.get("fresh"),
                    "age": round(it.age_seconds(), 1),
                    "title": it.text.splitlines()[0][:80],
                    "source": it.source,
                }
            )
            WebServer.broadcast(server, it)

        server.broadcast = broadcast  # type: ignore[method-assign]

        class Bot:
            def push(self, text: str) -> None:
                print("bot-enqueued", text.splitlines()[0][:60], flush=True)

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
        pipe = Pipeline(cfg, store, None, None, Bot(), None, server)
        inbox: asyncio.Queue = asyncio.Queue()
        ai_queue: asyncio.Queue = asyncio.Queue()
        tasks = [
            asyncio.create_task(feed.run(inbox, max_age)),
            asyncio.create_task(pipe.dispatch(inbox, ai_queue)),
        ]
        dbg = free_port()
        proc = subprocess.Popen(
            [
                "google-chrome",
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--disable-dev-shm-usage",
                "--lang=zh-CN",
                f"--remote-debugging-port={dbg}",
                f"--user-data-dir=/tmp/sse-default-rss-chrome-{dbg}",
                "--window-size=1280,900",
                f"http://127.0.0.1:{port}/",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        session = ClientSession()
        try:
            page = None
            for _ in range(80):
                try:
                    async with session.get(f"http://127.0.0.1:{dbg}/json") as resp:
                        tabs = await resp.json()
                    page = next((t for t in tabs if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                    if page:
                        break
                except Exception:
                    await asyncio.sleep(0.1)
            cdp = CDP(await session.ws_connect(page["webSocketDebuggerUrl"]))
            await cdp.call("Page.enable")
            expr = """(() => ({
              live: document.querySelector('#liveText').textContent.trim(),
              uids: [...document.querySelectorAll('[data-uid]')].map(el => el.dataset.uid),
              all: (document.querySelector('[data-n=""]') || {}).textContent || '',
            }))()"""
            deadline = time.time() + WAIT_S
            while time.time() < deadline and not broadcasts:
                await asyncio.sleep(5)
                print(
                    f"t={int(WAIT_S - (deadline - time.time()))}s new_total={feed.new_total} err={feed.last_error!r} broadcasts={len(broadcasts)} rows={len(store.query_items(limit=200))}",
                    flush=True,
                )
            print("BROADCASTS", broadcasts, flush=True)
            if not broadcasts:
                print("DEFAULT_FRESH_SSE_FAILED", flush=True)
                ages = []
                # Re-poll once only to report ages. This poll is observational and is not given a fresh flag.
                try:
                    current = await asyncio.wait_for(feed.poll(), 25)
                    ages = sorted(round(it.age_seconds()) for it in current)[:8]
                except Exception as e:
                    print(f"age-poll-failed {type(e).__name__}: {e}", flush=True)
                print("newest_ages_s", ages, "max_age_s", max_age, flush=True)
                return 2
            item = broadcasts[0]
            assert item["fresh"] is True
            assert item["age"] <= max_age
            seen = None
            until = time.time() + 15
            while time.time() < until:
                result = await cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                seen = (result.get("result") or {}).get("value")
                if seen and seen["uids"].count(item["uid"]) == 1:
                    break
                await asyncio.sleep(0.2)
            else:
                print("SSE_NOT_ON_PAGE", seen, flush=True)
                return 3
            print("ON_PAGE", seen, flush=True)
            shot = await cdp.call("Page.captureScreenshot", {"format": "png"})
            (MEDIA / "sse-external-default-sse.png").write_bytes(base64.b64decode(shot["data"]))
            await cdp.call("Page.reload", {"ignoreCache": True})
            until = time.time() + 10
            while time.time() < until:
                result = await cdp.call("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                seen = (result.get("result") or {}).get("value")
                if seen and seen["uids"].count(item["uid"]) == 1 and seen["live"] == "实时":
                    break
                await asyncio.sleep(0.2)
            else:
                print("REFRESH_MISSED", seen, flush=True)
                return 4
            shot = await cdp.call("Page.captureScreenshot", {"format": "png"})
            (MEDIA / "sse-external-default-refresh.png").write_bytes(base64.b64decode(shot["data"]))
            rows = store.query_items(limit=200)
            assert sum(1 for r in rows if r["uid"] == item["uid"]) == 1
            print("DEFAULT_FRESH_SSE_OK", item, "rows", len(rows), flush=True)
            return 0
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                os_kill = __import__("os").killpg
                os_kill(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await session.close()
            await runner.cleanup()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
