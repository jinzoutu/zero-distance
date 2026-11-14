from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class Item:
    """One piece of incoming information (a tweet, a news article, an exchange announcement)."""

    uid: str  # globally unique, e.g. "tw:123", "rss:<link>", "binance:289917"
    kind: str  # "tweet" | "news" | "exchange"
    source: str  # e.g. "@cz_binance", "CoinDesk", "Binance 上币"
    text: str
    url: str = ""
    author: str = ""
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    extra: dict = field(default_factory=dict)  # engagement stats, account note, etc.

    def to_dict(self) -> dict:
        return {
            "uid": self.uid, "kind": self.kind, "source": self.source, "author": self.author,
            "text": self.text, "url": self.url, "published": self.published_at.timestamp(),
            "note": self.extra.get("note", ""), "stats": self.extra.get("stats", ""),
        }

    def age_seconds(self) -> float:
        return (datetime.now(timezone.utc) - self.published_at).total_seconds()

    def prompt_block(self, idx: int) -> str:
        lines = [f"[{idx}] 类型={self.kind} 来源={self.source}"]
        if self.author:
            lines.append(f"作者={self.author}")
        note = self.extra.get("note")
        if note:
            lines.append(f"来源说明={note}")
        lines.append(f"发布时间(UTC)={self.published_at:%Y-%m-%d %H:%M:%S}（约 {int(self.age_seconds())} 秒前）")
        stats = self.extra.get("stats")
        if stats:
            lines.append(f"互动={stats}")
        lines.append("内容:\n" + self.text.strip()[:2500])
        return "\n".join(lines)
