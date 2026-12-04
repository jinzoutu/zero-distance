"""Entry point: python -m monitor [--config config.yaml] [--test-telegram]"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
from pathlib import Path

import httpx
import yaml

from .analyzer import Analyzer
from .market import Market
from .models import Item
from .notifier import Telegram, format_alert, format_raw
from .sources.base import Source
from .sources.exchanges import BinanceAnnouncements, BybitAnnouncements, OkxAnnouncements
from .sources.rss import RssFeed
from .sources.twitter import build_twitter_sources
from .sources.x_api import XAuth, build_x_sources
from .store import Store
from .research import build_engine
from .research.demo import DemoFeed, autoplay, scenario_items
from .web import WebServer

log = logging.getLogger("monitor")


def load_env(path: str = ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines); real environment variables win."""
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def build_sources(cfg: dict, http: httpx.AsyncClient, store: Store) -> list[Source]:
    sources: list[Source] = []

    tw = cfg.get("twitter") or {}
    env = os.environ.get
    x_bearer, x_key, x_secret = env("X_BEARER_TOKEN", ""), env("X_API_KEY", ""), env("X_API_SECRET", "")
    tw_key = env("TWITTERAPI_IO_KEY", "")
    if not tw.get("enabled", True):
        pass
    elif x_bearer or (x_key and x_secret):
        # 首选 X 官方 API（app-only 认证）
        sources += build_x_sources(http, store, XAuth(x_bearer, x_key, x_secret), tw)
        log.info("推特：使用 X 官方 API")
    elif tw_key:
        sources += build_twitter_sources(http, store, tw_key, tw)
        log.info("推特：使用 twitterapi.io")
    else:
        log.warning("没有设置 X_BEARER_TOKEN（或 X_API_KEY + X_API_SECRET），跳过推特监控")

    news = cfg.get("news") or {}
    for f in news.get("feeds") or []:
        if f.get("enabled", True):
            sources.append(RssFeed(http, store, f["name"], f["url"], float(f.get("interval_seconds", news.get("interval_seconds", 60))), f.get("note", "")))

    ex = cfg.get("exchanges") or {}
    iv = float(ex.get("interval_seconds", 20))
    if ex.get("binance", True):
        sources += [BinanceAnnouncements(http, store, 48, iv), BinanceAnnouncements(http, store, 161, iv)]
    if ex.get("okx", True):
        sources.append(OkxAnnouncements(http, store, iv))
    if ex.get("bybit", True):
        sources.append(BybitAnnouncements(http, store, iv))
    return sources


class Pipeline:
    def __init__(self, cfg: dict, store: Store, analyzer: Analyzer | None, market: Market, raw_tg: Telegram,
                 ai_tg: Telegram, web: WebServer | None, research=None):
        a = cfg.get("analysis") or {}
        self.web = web
        self.research = research
        rf = cfg.get("raw_feed") or {}
        self.raw_enabled = rf.get("enabled", True)
        self.raw_kinds = set(rf.get("kinds") or ["tweet", "exchange", "news"])
        self.min_score = int(a.get("alert_min_score", 6))
        self.batch_window = float(a.get("batch_window_seconds", 2))
        self.batch_max = int(a.get("batch_max_items", 12))
        self.ignore = [k.lower() for k in a.get("ignore_keywords") or []]
        self.store, self.analyzer, self.market = store, analyzer, market
        self.raw_tg, self.ai_tg = raw_tg, ai_tg
        self.sem = asyncio.Semaphore(int(a.get("max_concurrent_calls", 3)))
        self._tasks: set[asyncio.Task] = set()

    async def _collect(self, queue: asyncio.Queue[Item]) -> list[Item]:
        first = await queue.get()
        batch = [first]
        if first.kind == "exchange":  # exchange announcements: no waiting
            window = 0.2
        else:
            window = self.batch_window
        loop = asyncio.get_running_loop()
        deadline = loop.time() + window
        while len(batch) < self.batch_max:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(queue.get(), remaining))
            except asyncio.TimeoutError:
                break
        return batch

    async def _process(self, batch: list[Item]) -> None:
        async with self.sem:
            try:
                results = await self.analyzer.analyze(batch, self.store.recent_alert_headlines())
            except Exception as e:
                log.error("analysis failed for %d items: %s: %s", len(batch), type(e).__name__, e)
                return
        for it, r in zip(batch, results):
            if r is None:
                continue
            alert = r["score"] >= self.min_score and not r.get("is_duplicate")
            log.info("[%s/10]%s %s | %s", r["score"], " DUP" if r.get("is_duplicate") else "", it.source, r["headline"])
            if alert:
                prices = await self.market.snapshot(r.get("assets", []))
                self.ai_tg.push(format_alert(it, r, prices))
            self.store.log_analysis(it.uid, it.source, it.text, it.url, r["score"], alert, r)

    async def dispatch(self, inbox: asyncio.Queue[Item], ai_queue: asyncio.Queue[Item]) -> None:
        """Every new item: push to the raw-feed bot immediately, then hand it to the AI."""
        while True:
            it = await inbox.get()
            if self.ignore and any(k in it.text.lower() for k in self.ignore):
                continue
            self.store.save_item(it)  # history for the web page (incl. warmup items)
            if not it.extra.get("fresh"):
                continue
            if self.web:
                self.web.broadcast(it)
            if self.research:
                self.research.maybe_auto(it)
            if self.raw_enabled and it.kind in self.raw_kinds:
                self.raw_tg.push(format_raw(it))
            if self.analyzer:
                ai_queue.put_nowait(it)

    async def run(self, queue: asyncio.Queue[Item]) -> None:
        while True:
            batch = await self._collect(queue)
            if batch:
                t = asyncio.create_task(self._process(batch))
                self._tasks.add(t)
                t.add_done_callback(self._tasks.discard)


async def housekeeping(store: Store) -> None:
    while True:
        await asyncio.sleep(3600)
        store.prune()


async def main_async(args: argparse.Namespace) -> None:
    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    # 演示模式用单独的数据库，不污染真实数据
    store = Store(os.environ.get("DB_PATH") or ("data/demo.db" if args.demo else "data/monitor.db"))
    async with httpx.AsyncClient(http2=False) as http:
        env = os.environ.get
        raw_tg = Telegram(http, env("TELEGRAM_RAW_BOT_TOKEN"), env("TELEGRAM_RAW_CHAT_ID"), label="消息快推")
        ai_tg = Telegram(
            http,
            env("TELEGRAM_AI_BOT_TOKEN") or env("TELEGRAM_BOT_TOKEN"),
            env("TELEGRAM_AI_CHAT_ID") or env("TELEGRAM_CHAT_ID"),
            label="AI 分析",
        )
        if args.test_telegram:
            for t, name in ((raw_tg, "消息快推"), (ai_tg, "AI 分析")):
                if t.enabled:
                    await t.send(f"✅ zero-distance【{name}】bot 测试成功")
                    print(f"已向【{name}】bot 发送测试消息，请检查 Telegram")
                else:
                    print(f"【{name}】bot 未配置（.env 里没有 token / chat id），跳过")
            return

        acfg = cfg.get("analysis") or {}
        analyzer = None
        if acfg.get("enabled", False):
            if os.environ.get("ANTHROPIC_API_KEY"):
                model = os.environ.get("CLAUDE_MODEL") or acfg.get("model", "claude-opus-5-5")
                analyzer = Analyzer(model, acfg.get("effort", "low"))
            else:
                log.warning("analysis.enabled=true 但没有 ANTHROPIC_API_KEY，AI 分析不启动")

        sources = [DemoFeed(http, store)] if args.demo else build_sources(cfg, http, store)

        class Publisher:  # AI 研究员的推送出口：复用 Bot 2【AI 分析】
            enabled = ai_tg.enabled

            def __call__(self, text: str) -> bool:
                if ai_tg.enabled:
                    ai_tg.push(text)
                return ai_tg.enabled

        research = build_engine(cfg, store, Publisher())
        wcfg = cfg.get("web") or {}
        webserver = None
        if wcfg.get("enabled", True):
            webserver = WebServer(store, sources, wcfg.get("host", "0.0.0.0"), int(os.environ.get("WEB_PORT") or wcfg.get("port", 8080)),
                                  os.environ.get("WEB_PASSWORD"), analysis=analyzer is not None)
        pipeline = Pipeline(cfg, store, analyzer, Market(http), raw_tg, ai_tg, webserver, research)
        inbox: asyncio.Queue[Item] = asyncio.Queue()

        def inject_demo(name: str) -> None:
            related, trigger = scenario_items(name)
            for it in related:  # 相关消息直接入库（搜集员会检索到），并推到资讯流
                store.mark_seen(it.uid)
                store.save_item(it)
                if webserver:
                    webserver.broadcast(it)
            store.mark_seen(trigger.uid)
            inbox.put_nowait(trigger)  # 触发消息走和真实消息完全一样的路径

        if webserver:
            webserver.research = research
            webserver.inject_demo = inject_demo
        max_age = float(cfg.get("max_item_age_minutes", 120)) * 60

        log.info("starting %d sources: %s", len(sources), ", ".join(s.name for s in sources))
        log.info("AI 分析: %s", f"开启 ({analyzer.model})" if analyzer else "关闭")
        if not raw_tg.enabled:
            log.info("Telegram【消息快推】bot 未配置，不推送")
        if webserver:
            await webserver.start()
            if not webserver.password:
                log.warning("没有设置 WEB_PASSWORD，任何人知道地址都能打开资讯页面")
        await raw_tg.send(f"🟢 zero-distance 已启动（消息快推）\n数据源: {len(sources)} 个，新消息到达即推送")
        if analyzer:
            await ai_tg.send(f"🟢 zero-distance 已启动（AI 分析）\n模型: {analyzer.model}\n推送阈值: ≥{pipeline.min_score} 分")

        ai_queue: asyncio.Queue[Item] = asyncio.Queue()
        tasks = [asyncio.create_task(s.run(inbox, max_age)) for s in sources]
        tasks.append(asyncio.create_task(pipeline.dispatch(inbox, ai_queue)))
        tasks.append(asyncio.create_task(raw_tg.run()))
        if analyzer:
            tasks += [asyncio.create_task(pipeline.run(ai_queue)), asyncio.create_task(ai_tg.run())]
        tasks.append(asyncio.create_task(housekeeping(store)))
        if research:
            tasks.append(asyncio.create_task(research.run()))
            if args.demo:
                tasks.append(asyncio.create_task(autoplay(inject_demo)))
        await asyncio.gather(*tasks)


def main() -> None:
    ap = argparse.ArgumentParser(prog="monitor")
    ap.add_argument("--config", default=os.environ.get("CONFIG_PATH", "config.yaml"))
    ap.add_argument("--env", default=".env")
    ap.add_argument("--test-telegram", action="store_true", help="发送一条测试消息后退出")
    ap.add_argument("--demo", action="store_true",
                    help="演示模式：不连真实数据源，自动播放 AI 研究员的四个演示场景（不需要任何 API key）")
    args = ap.parse_args()
    load_env(args.env)
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
