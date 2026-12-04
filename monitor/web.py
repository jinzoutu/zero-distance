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

from .models import Item
from .sources.base import Source
from .store import Store

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"

# A client at this depth is behind the store. Drop the socket instead of
# skipping frames while the page still says it is live. The missed uid is
# already in SQLite and comes back through /api/items. Store.prune still
# deletes rows fetched more than 14 days ago; this limit does not change that.
MAX_CLIENT_QUEUE = 1000
_OVERFLOW = object()


class WebServer:
    def __init__(self, store: Store, sources: list[Source], host: str, port: int, password: str | None, *, analysis: bool = False):
        self.store = store
        self.sources = sources
        self.host = host
        self.port = port
        self.password = password or ""
        # Production __main__.py passes analysis=analyzer is not None.
        # False keeps AI controls hidden and does not change the SSE overflow path.
        self.analysis = bool(analysis)
        self.clients: set[asyncio.Queue[object]] = set()
        self.started = time.time()
        self.research = None  # ResearchEngine，由 __main__ 设置
        self.inject_demo = None  # (scenario) -> None，注入一个演示场景

    # -- live push --------------------------------------------------------------
    def broadcast(self, item: Item) -> None:
        data = json.dumps(item.to_dict(), ensure_ascii=False)
        for q in list(self.clients):
            if q.qsize() >= MAX_CLIENT_QUEUE:
                self._drop_overflow(q)
            else:
                q.put_nowait(data)

    def _drop_overflow(self, q: asyncio.Queue[object]) -> None:
        """Remove a stuck client and wake its stream so the socket closes."""
        self.clients.discard(q)
        while True:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break
        q.put_nowait(_OVERFLOW)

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
                    status=401, text="需要密码", headers={"WWW-Authenticate": 'Basic realm="zero-distance", charset="UTF-8"'}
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
        # Same connection, no await between the two reads: the badge and the
        # rows are one SQLite snapshot, not the 30s /api/status poll.
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        today = self.store.count_items_since(midnight)
        return web.json_response({"items": rows, "today": today}, dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def status(self, request: web.Request) -> web.Response:
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        yesterday = midnight - 86400
        today = self.store.count_items_since(midnight)
        since_yday = self.store.count_items_since(yesterday)
        yday_only = {k: max(0, (since_yday.get(k) or 0) - (today.get(k) or 0)) for k in set(since_yday) | set(today)}
        ai_today = self.store.count_ai_since(midnight, 6)
        ai_since_yday = self.store.count_ai_since(yesterday, 6)
        return web.json_response(
            {
                "now": time.time(),
                "started": self.started,
                "analysis": self.analysis,
                "today": today,
                "yesterday": yday_only,
                "ai_high_today": ai_today,
                "ai_high_yesterday": max(0, ai_since_yday - ai_today),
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
        q: asyncio.Queue[object] = asyncio.Queue()
        self.clients.add(q)
        try:
            await resp.write(b"retry: 3000\n\n")
            while True:
                try:
                    data = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    await resp.write(b": ping\n\n")  # keeps proxies / mobile networks from dropping it
                    continue
                if data is _OVERFLOW:
                    await resp.write(b'event: gap\ndata: {"reason":"queue_overflow"}\n\n')
                    break
                await resp.write(f"data: {data}\n\n".encode())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.clients.discard(q)
        return resp

    # -- AI 研究员 -------------------------------------------------------------------
    def _need_research(self) -> None:
        if not self.research:
            raise web.HTTPServiceUnavailable(text="AI 研究员未启用（config.yaml 里 research.enabled）")

    @staticmethod
    def _json(data, status: int = 200) -> web.Response:
        return web.json_response(data, status=status, dumps=lambda o: json.dumps(o, ensure_ascii=False))

    async def research_tasks(self, request: web.Request) -> web.Response:
        self._need_research()
        from .research.demo import scenario_menu

        r = self.research
        # 先给序号再给快照：浏览器拿 seq 去订阅事件流，两步之间发生的事件会被补发，不会丢
        return self._json({"seq": r.seq, "now": time.time(), "info": r.info(), "tasks": r.list(), "scenarios": scenario_menu()})

    async def research_create(self, request: web.Request) -> web.Response:
        self._need_research()
        body = await request.json()
        uid = str(body.get("uid", ""))
        row = self.store.get_item(uid)
        if not row:
            return self._json({"error": "找不到这条消息"}, 404)
        task, created = self.research.create(row, "手动发起")
        return self._json({"id": task.id, "created": created})

    async def research_action(self, request: web.Request) -> web.Response:
        self._need_research()
        body = await request.json()
        status, msg = self.research.act(request.match_info["tid"], str(body.get("action", "")), body)
        return self._json({"ok": status == 200, "message": msg}, status)

    async def research_demo(self, request: web.Request) -> web.Response:
        self._need_research()
        from .research.demo import SCENARIOS

        body = await request.json()
        name = str(body.get("scenario", ""))
        if name not in SCENARIOS or not self.inject_demo:
            return self._json({"error": "未知场景"}, 400)
        self.inject_demo(name)
        return self._json({"ok": True})

    async def research_stream(self, request: web.Request) -> web.StreamResponse:
        self._need_research()
        r = self.research
        last = request.headers.get("Last-Event-ID") or request.query.get("since") or ""
        resp = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )
        await resp.prepare(request)
        q = r.subscribe()  # 先订阅再算补发，避免两步之间漏事件；重复的用 seq 去掉
        try:
            await resp.write(b"retry: 3000\n\n")
            sent = r.seq
            if last.isdigit():
                backlog = r.replay(int(last))
                if backlog is None:
                    await resp.write(f"id: {r.seq}\nevent: reset\ndata: {{}}\n\n".encode())
                else:
                    for seq, etype, data in backlog:
                        await resp.write(f"id: {seq}\nevent: {etype}\ndata: {data}\n\n".encode())
                    sent = backlog[-1][0] if backlog else int(last)
            while True:
                try:
                    seq, etype, data = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    await resp.write(b": ping\n\n")
                    continue
                if seq <= sent:
                    continue
                sent = seq
                await resp.write(f"id: {seq}\nevent: {etype}\ndata: {data}\n\n".encode())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            r.unsubscribe(q)
        return resp

    @staticmethod
    async def _cache_assets(request: web.Request, response: web.StreamResponse) -> None:
        if request.path.startswith("/assets/") and response.status == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"

    async def start(self) -> None:
        app = web.Application(middlewares=[self.auth])
        app.router.add_get("/", self.index)
        app.router.add_get("/api/items", self.items)
        app.router.add_get("/api/status", self.status)
        app.router.add_get("/api/stream", self.stream)
        app.router.add_get("/api/research/tasks", self.research_tasks)
        app.router.add_post("/api/research/tasks", self.research_create)
        app.router.add_post("/api/research/tasks/{tid}/action", self.research_action)
        app.router.add_get("/api/research/stream", self.research_stream)
        app.router.add_post("/api/research/demo", self.research_demo)
        # React 构建产物（web/ 目录 npm run build 生成）。文件名带内容哈希，可以放心长期缓存。
        assets = STATIC / "assets"
        if assets.is_dir():
            app.router.add_static("/assets", assets)
            app.on_response_prepare.append(self._cache_assets)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, self.host, self.port).start()
        log.info("资讯页面: http://%s:%d %s", self.host, self.port, "(已设密码)" if self.password else "(未设密码!)")
