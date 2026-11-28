from __future__ import annotations

import asyncio
import logging
import random
import time

import httpx

from ..models import Item
from ..store import Store

log = logging.getLogger(__name__)

UA = "Mozilla/5.0 (compatible; zero-distance/0.1)"


class SourceError(Exception):
    def __init__(self, msg: str, backoff: float = 0):
        super().__init__(msg)
        self.backoff = backoff  # extra seconds to wait before the next poll


class Source:
    """A pollable source. Subclasses implement poll(); the runner handles dedupe, warmup and errors."""

    name = "source"
    interval: float = 60

    def __init__(self, http: httpx.AsyncClient, store: Store):
        self.http = http
        self.store = store
        # health info for the web page
        self.last_ok: float | None = None
        self.last_error: str = ""
        self.new_total = 0

    async def poll(self) -> list[Item]:
        raise NotImplementedError

    async def run(self, queue: asyncio.Queue[Item], max_age_s: float) -> None:
        # First poll after (re)start only records what already exists, so a restart
        # doesn't flood the AI + Telegram with old items.
        warm_key = f"warm:{self.name}"
        warmed = self.store.get(warm_key) == "1"
        errors = 0
        while True:
            try:
                items = await self.poll()
                new = 0
                for it in items:
                    if not self.store.mark_seen(it.uid):
                        continue
                    # "fresh" = genuinely new since we started watching; only fresh items get pushed.
                    # Warmup / stale items are still stored so the web page has history.
                    fresh = warmed and it.age_seconds() <= max_age_s
                    it.extra["fresh"] = fresh
                    new += fresh
                    await queue.put(it)
                self.last_ok, self.last_error = time.time(), ""
                self.new_total += new
                if not warmed:
                    self.store.set(warm_key, "1")
                    warmed = True
                    log.info("[%s] warmed up with %d existing items", self.name, len(items))
                elif new:
                    log.info("[%s] %d new items", self.name, new)
                errors = 0
                await asyncio.sleep(self.interval * random.uniform(0.9, 1.1))
            except asyncio.CancelledError:
                raise
            except Exception as e:  # keep every source alive no matter what
                errors += 1
                self.last_error = f"{type(e).__name__}: {str(e).splitlines()[0][:120] if str(e) else ''}"
                extra = e.backoff if isinstance(e, SourceError) else 0
                wait = min(self.interval * (2 ** min(errors, 5)), 900) + extra
                log.warning("[%s] poll failed (%s: %s); retry in %.0fs", self.name, type(e).__name__, e, wait)
                await asyncio.sleep(wait)
