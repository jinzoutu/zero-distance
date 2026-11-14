"""资讯页面: a small web server with history API + Server-Sent Events for live items."""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import logging
import time
from pathlib import Path

from aiohttp import web

from .analysis_common import public_ai
from .models import Item
from .sources.base import Source
from .store import Store

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"


class WebServer:
    def __init__(self, store: Store, sources: list[Source], host: str, port: int, password: str | None, *, analysis: bool = False):
        self.store = store
        self.sources = sources
        self.host = host
        self.port = port
        self.password = password or ""
        self.analysis = bool(analysis)
        self.clients: set[asyncio.Queue[str]] = set()
        self.started = time.time()

    # -- live push --------------------------------------------------------------
    def _fanout(self, frame: str) -> None:
        for q in list(self.clients):
            if q.qsize() < 1000:  # a stuck client must not grow memory forever
                q.put_nowait(frame)

    def broadcast(self, item: Item) -> None:
        """Unnamed SSE message. Browsers deliver it to EventSource.onmessage."""
        data = json.dumps(item.to_dict(), ensure_ascii=False)
        self._fanout(f"data: {data}\n\n")

    def broadcast_analysis(self, uid: str, result: dict) -> None:
        """Named SSE event so the page can patch one card without a new item."""
        payload = json.dumps({"uid": uid, "ai": public_ai(result)}, ensure_ascii=False)
        self._fanout(f"event: analysis\ndata: {payload}\n\n")

    # -- http ---------------------------------------------------------------------
    @web.middleware
    async def auth(self, request: web.Request, handler):
        if self.password:
            ok = False
            header = request.headers.get("Authorization", "")
            if header.startswith("Basic "):
                try:
                    _, _, pw = base64.b64decode(header[6:]).decode().partition(":")
                    ok = hmac.compare_digest(pw, self.password)
                except Exception:
                    ok = False
            if not ok:
                return web.Response(
                    status=401, text="需要密码", headers={"WWW-Authenticate": 'Basic realm="monitor-x", charset="UTF-8"'}
                )
        return await handler(request)

    async def index(self, request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    async def items(self, request: web.Request) -> web.Response:
        kinds = [k for k in request.query.get("kind", "").split(",") if k]
        q = request.query.get("q", "").strip()
        before = request.query.get("before")
        limit = min(int(request.query.get("limit", 50)), 200)
        rows = self.store.query_items(kinds or None, q, float(before) if before else None, limit)
        return web.json_response(rows, dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def status(self, request: web.Request) -> web.Response:
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        return web.json_response(
            {
                "now": time.time(),
                "started": self.started,
                "analysis": self.analysis,
                "today": self.store.count_items_since(midnight),
                "sources": [
                    {
                        "name": s.name,
                        "interval": s.interval,
                        "last_ok": s.last_ok,
                        "error": s.last_error,
                        "new_total": s.new_total,
                    }
                    for s in self.sources
                ],
            },
            dumps=lambda o: json.dumps(o, ensure_ascii=False),
        )

    async def stream(self, request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )
        await resp.prepare(request)
        q: asyncio.Queue[str] = asyncio.Queue()
        self.clients.add(q)
        try:
            await resp.write(b"retry: 3000\n\n")
            while True:
                try:
                    frame = await asyncio.wait_for(q.get(), 15)
                    await resp.write(frame.encode())
                except asyncio.TimeoutError:
                    await resp.write(b": ping\n\n")  # keeps proxies / mobile networks from dropping it
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.clients.discard(q)
        return resp

    async def start(self) -> None:
        app = web.Application(middlewares=[self.auth])
        app.router.add_get("/", self.index)
        app.router.add_get("/api/items", self.items)
        app.router.add_get("/api/status", self.status)
        app.router.add_get("/api/stream", self.stream)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, self.host, self.port).start()
        log.info("资讯页面: http://%s:%d %s", self.host, self.port, "(已设密码)" if self.password else "(未设密码!)")
