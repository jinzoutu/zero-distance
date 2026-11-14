from __future__ import annotations

import asyncio
import html
import logging

import httpx

from .models import Item

log = logging.getLogger(__name__)

_DIR = {"利多": "🟢", "利空": "🔴", "中性": "⚪", "不确定": "🟡"}


def _ago(sec: float) -> str:
    sec = int(max(sec, 0))
    if sec < 60:
        return f"{sec}秒前"
    if sec < 3600:
        return f"{sec // 60}分钟前"
    return f"{sec // 3600}小时前"


def format_alert(item: Item, r: dict, prices: list[str]) -> str:
    e = html.escape
    score = r["score"]
    level = "🚨" if score >= 8 else "⚡" if score >= 6 else "ℹ️"
    lines = [
        f"{level} <b>[{score}/10] {_DIR.get(r['direction'], '')} {e(r['direction'])}</b> · {e(r['category'])} · {e(r['horizon'])}",
        f"<b>{e(r['headline'])}</b>",
    ]
    if prices:
        lines.append("💰 " + " | ".join(e(p) for p in prices))
    elif r.get("assets"):
        lines.append("💰 " + e(", ".join(r["assets"])))
    lines.append(f"📊 {e(r['analysis'])}")
    if r.get("risk"):
        lines.append(f"⚠️ {e(r['risk'])}")
    lines.append(f"📡 {e(item.source)} · {_ago(item.age_seconds())}")
    snippet = item.text.strip()
    if len(snippet) > 400:
        snippet = snippet[:400] + "…"
    lines.append(f"<blockquote>{e(snippet)}</blockquote>")
    if item.url:
        lines.append(f'<a href="{e(item.url, quote=True)}">查看原文</a>')
    return "\n".join(lines)


_KIND = {"tweet": "🐦", "exchange": "🏦", "news": "📰"}


def format_raw(item: Item) -> str:
    """Raw feed message: pushed the moment an item arrives, before any AI analysis."""
    e = html.escape
    text = item.text.strip()
    if len(text) > 1200:
        text = text[:1200] + "…"
    head = f"{_KIND.get(item.kind, '•')} <b>{e(item.source)}</b> · {_ago(item.age_seconds())}"
    if item.url:
        head += f' · <a href="{e(item.url, quote=True)}">原文</a>'
    return f"{head}\n{e(text)}"


class Telegram:
    """One bot -> one chat. Messages go through a queue that respects Telegram's rate limits
    (~1 msg/s per private chat, 20 msg/min per group); during bursts queued messages are merged."""

    MAX_LEN = 3900  # Telegram hard limit is 4096

    def __init__(self, http: httpx.AsyncClient, token: str | None, chat_id: str | None, label: str = "telegram"):
        self.http = http
        self.token = token
        self.chat_id = chat_id
        self.label = label
        is_group = str(chat_id or "").startswith("-")
        self.min_interval = 3.1 if is_group else 1.05
        self.queue: asyncio.Queue[str] = asyncio.Queue()

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def push(self, text: str) -> None:
        """Non-blocking: enqueue for the sender loop."""
        if self.enabled:
            self.queue.put_nowait(text)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            parts = [await self.queue.get()]
            # Burst: merge whatever is already waiting into one message so nothing lags behind.
            while not self.queue.empty():
                nxt = self.queue._queue[0]  # peek
                if sum(len(x) + 2 for x in parts) + len(nxt) > self.MAX_LEN:
                    break
                parts.append(self.queue.get_nowait())
            t0 = loop.time()
            await self.send("\n\n".join(parts))
            await asyncio.sleep(max(0.0, self.min_interval - (loop.time() - t0)))

    async def send(self, text: str, _retries: int = 3) -> None:
        if not self.enabled:
            return
        for attempt in range(_retries):
            try:
                r = await self.http.post(
                    f"https://api.telegram.org/bot{self.token}/sendMessage",
                    json={
                        "chat_id": self.chat_id,
                        "text": text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=15,
                )
                if r.status_code == 200:
                    return
                if r.status_code == 429:
                    wait = (r.json().get("parameters") or {}).get("retry_after", 5)
                    log.warning("[%s] telegram rate limited, waiting %ss", self.label, wait)
                    await asyncio.sleep(wait)
                    continue
                log.warning("[%s] telegram send failed %s: %s", self.label, r.status_code, r.text[:300])
                return
            except Exception as ex:
                log.warning("[%s] telegram send error: %s", self.label, ex)
                await asyncio.sleep(2 * (attempt + 1))
