"""Spot price snapshot for the assets an alert mentions (OKX public API, no key)."""
from __future__ import annotations

import asyncio
import time

import httpx

_SKIP = {"USDT", "USDC", "USD", "DAI", "FDUSD", "USDE", "SPX", "NDX", "DXY", "GOLD", "XAU"}


class Market:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self._cache: dict[str, tuple[float, str | None]] = {}

    async def _one(self, sym: str) -> str | None:
        hit = self._cache.get(sym)
        if hit and time.time() - hit[0] < 15:
            return hit[1]
        val = None
        try:
            r = await self.http.get(
                "https://www.okx.com/api/v5/market/ticker", params={"instId": f"{sym}-USDT"}, timeout=5
            )
            d = r.json().get("data") or []
            if d:
                last, open24 = float(d[0]["last"]), float(d[0]["open24h"])
                chg = (last / open24 - 1) * 100 if open24 else 0
                val = f"{sym} ${last:,.6g} ({chg:+.1f}% 24h)"
        except Exception:
            val = None
        self._cache[sym] = (time.time(), val)
        return val

    async def snapshot(self, assets: list[str]) -> list[str]:
        syms = [a for a in dict.fromkeys(assets) if a and a not in _SKIP][:5]
        res = await asyncio.gather(*(self._one(s) for s in syms))
        return [r for r in res if r] + [f"{s}（OKX 无现货）" for s, r in zip(syms, res) if not r]
