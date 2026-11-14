"""Run the real monitor against a local fake xAI server. No API key required.

A tiny RSS feed emits a new headline every few seconds. The fake model waits
about 1.2s and returns a random score, so a card shows up first and the badge
follows roughly 1–3 seconds later.

    uv run python scripts/fake_ai_demo.py

Then open http://127.0.0.1:8765 . Ctrl+C stops it.
Telegram is used only when TELEGRAM_* is already in the environment or .env.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import sys
import tempfile
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

# `python scripts/fake_ai_demo.py` puts scripts/ on sys.path, not the repo root.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from aiohttp import web

from monitor.__main__ import load_env, main_async
from monitor.store import Store

FEED_NAME = "本地演示"
API_PORT = 8791
WEB_PORT = 8765


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(_amain())
    except KeyboardInterrupt:
        print("已停止")


async def _amain() -> None:
    state = {"n": 0}
    app = web.Application()
    app.router.add_get("/feed.xml", lambda request: _feed(state))
    app.router.add_post("/v1/chat/completions", _complete)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", API_PORT).start()
    except OSError as e:
        print(f"假 xAI 端口 {API_PORT} 被占用：{e}")
        await runner.cleanup()
        return

    tmp = Path(tempfile.mkdtemp(prefix="monitor-x-demo-"))
    db_path = tmp / "monitor.db"
    cfg_path = tmp / "config.yaml"
    cfg_path.write_text(_config(API_PORT), encoding="utf-8")
    # First poll would otherwise be warmup and would not reach the page or the AI.
    store = Store(db_path)
    store.set(f"warm:rss:{FEED_NAME}", "1")
    store.db.close()

    load_env(".env")
    os.environ["XAI_API_KEY"] = "demo-not-a-real-key"
    os.environ["XAI_BASE_URL"] = f"http://127.0.0.1:{API_PORT}/v1"
    os.environ["DB_PATH"] = str(db_path)
    os.environ["WEB_PORT"] = str(WEB_PORT)
    os.environ.setdefault("WEB_PASSWORD", "")

    print(f"假 xAI：http://127.0.0.1:{API_PORT}/v1")
    print(f"资讯页面：http://127.0.0.1:{WEB_PORT}")
    if os.environ.get("WEB_PASSWORD"):
        print("页面密码来自当前环境的 WEB_PASSWORD")
    else:
        print("这次演示没有设置页面密码")
    print("新消息会先出现在页面上，大约 1–3 秒后同一张卡片出现 AI 徽章。按 Ctrl+C 停止。")

    args = argparse.Namespace(config=str(cfg_path), env=str(tmp / "empty.env"), test_telegram=False)
    try:
        await main_async(args)
    finally:
        await runner.cleanup()


async def _feed(state: dict) -> web.Response:
    state["n"] += 1
    now = format_datetime(datetime.now(timezone.utc))
    items = []
    for n in range(1, state["n"] + 1):
        items.append(
            f"<item><title>Binance 宣布上线 DEMO{n} 现货</title>"
            f"<link>http://127.0.0.1/demo/{n}</link><guid>demo-{n}</guid>"
            f"<pubDate>{now}</pubDate><description>演示消息 {n}，用来看 AI 徽章。</description></item>"
        )
    xml = "<?xml version='1.0' encoding='utf-8'?><rss version='2.0'><channel><title>demo</title>" + "".join(items) + "</channel></rss>"
    return web.Response(text=xml, content_type="application/rss+xml")


async def _complete(request: web.Request) -> web.Response:
    body = await request.json()
    user = ""
    for message in body.get("messages") or []:
        if message.get("role") == "user":
            user = message.get("content") or ""
    n = max(1, user.count("类型="))
    await asyncio.sleep(1.2)
    results = []
    for i in range(n):
        score = random.randint(0, 10)
        results.append({
            "index": i,
            "score": score,
            "is_duplicate": score % 4 == 0,
            "category": "上币" if score >= 6 else "其他",
            "direction": random.choice(["利多", "利空", "中性"]),
            "assets": ["BTC"] if score >= 5 else [],
            "horizon": "即时(分钟级)",
            "headline": f"演示评分 {score} 分",
            "analysis": "这是本地假模型生成的说明，用来确认徽章会补在同一张卡片上。",
            "risk": "不是真实行情。",
        })
    payload = {
        "choices": [{"message": {"role": "assistant", "content": json.dumps({"results": results}, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 80, "completion_tokens": 40, "total_tokens": 120},
    }
    return web.json_response(payload)


def _config(api_port: int) -> str:
    return f"""
max_item_age_minutes: 180
web:
  enabled: true
  host: 127.0.0.1
  port: {WEB_PORT}
raw_feed:
  enabled: true
  kinds: [news]
analysis:
  enabled: true
  provider: xai
  model: ""
  kinds: [news]
  max_calls_per_hour: 120
  alert_min_score: 6
  batch_window_seconds: 0.4
  batch_max_items: 4
  max_concurrent_calls: 2
twitter:
  enabled: false
news:
  interval_seconds: 4
  feeds:
    - {{ name: {FEED_NAME}, url: "http://127.0.0.1:{api_port}/feed.xml", interval_seconds: 4, note: "本地假数据" }}
exchanges:
  binance: false
  okx: false
  bybit: false
"""


if __name__ == "__main__":
    main()
