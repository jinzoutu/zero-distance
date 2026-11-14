"""Exchange announcements (listings / delistings / launches) via public endpoints, no key needed.

Note: Bybit's API is geo-blocked in some regions (e.g. US, mainland China). Run on a server in a
supported region (Singapore / Tokyo / HK / EU) if you need it.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx

from ..models import Item
from ..store import Store
from .base import UA, Source


def _ms(ts) -> datetime:
    try:
        return datetime.fromtimestamp(int(ts) / 1000, tz=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


class BinanceAnnouncements(Source):
    CATALOGS = {48: "Binance 新币上线", 161: "Binance 下架"}

    def __init__(self, http: httpx.AsyncClient, store: Store, catalog_id: int, interval: float):
        super().__init__(http, store)
        self.catalog_id = catalog_id
        self.label = self.CATALOGS.get(catalog_id, f"Binance 公告{catalog_id}")
        self.name = f"binance-{catalog_id}"
        self.interval = interval

    async def poll(self) -> list[Item]:
        r = await self.http.get(
            "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query",
            params={"type": 1, "catalogId": self.catalog_id, "pageNo": 1, "pageSize": 15},
            headers={"User-Agent": UA},
            timeout=15,
        )
        r.raise_for_status()
        out = []
        for cat in r.json()["data"]["catalogs"]:
            for a in cat.get("articles", []):
                out.append(
                    Item(
                        uid=f"binance:{a['id']}",
                        kind="exchange",
                        source=self.label,
                        text=a["title"],
                        url=f"https://www.binance.com/en/support/announcement/detail/{a['code']}",
                        published_at=_ms(a.get("releaseDate")),
                    )
                )
        return out


class OkxAnnouncements(Source):
    name = "okx"

    def __init__(self, http: httpx.AsyncClient, store: Store, interval: float):
        super().__init__(http, store)
        self.interval = interval

    async def poll(self) -> list[Item]:
        r = await self.http.get(
            "https://www.okx.com/api/v5/support/announcements",
            params={"page": 1},
            headers={"User-Agent": UA},
            timeout=15,
        )
        r.raise_for_status()
        out = []
        for page in r.json().get("data", []):
            for a in page.get("details", []):
                out.append(
                    Item(
                        uid=f"okx:{a['url']}",
                        kind="exchange",
                        source=f"OKX 公告 ({a.get('annType', '')})",
                        text=a["title"],
                        url=a["url"],
                        published_at=_ms(a.get("pTime")),
                    )
                )
        return out


class BybitAnnouncements(Source):
    name = "bybit"

    def __init__(self, http: httpx.AsyncClient, store: Store, interval: float):
        super().__init__(http, store)
        self.interval = interval

    async def poll(self) -> list[Item]:
        r = await self.http.get(
            "https://api.bybit.com/v5/announcements/index",
            params={"locale": "en-US", "limit": 20},
            headers={"User-Agent": UA},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        out = []
        for a in (data.get("result") or {}).get("list", []):
            typ = (a.get("type") or {}).get("title", "")
            text = a.get("title", "")
            if a.get("description"):
                text += "\n" + a["description"][:500]
            out.append(
                Item(
                    uid=f"bybit:{a.get('url') or a.get('title')}",
                    kind="exchange",
                    source=f"Bybit 公告 ({typ})" if typ else "Bybit 公告",
                    text=text,
                    url=a.get("url", ""),
                    published_at=_ms(a.get("publishTime") or a.get("dateTimestamp")),
                )
            )
        return out
