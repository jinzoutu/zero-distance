"""AI scoring of incoming items with Claude (structured JSON output, batched for cost + latency)."""
from __future__ import annotations

import json
import logging

import anthropic

from .models import Item

log = logging.getLogger(__name__)

# Models that support server-side refusal fallbacks (fallbacks="default").
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}

CATEGORIES = ["上币", "下架", "合约上线", "黑客/安全事件", "监管/法律", "ETF/机构", "宏观经济",
              "项目公告", "巨鲸/链上异动", "KOL/名人发言", "市场行情评论", "广告/噪音", "其他"]
DIRECTIONS = ["利多", "利空", "中性", "不确定"]
HORIZONS = ["即时(分钟级)", "短线(小时级)", "中线(天级以上)"]

SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer", "description": "对应输入条目的编号"},
                    "score": {"type": "integer", "description": "0-10 交易价值分"},
                    "is_duplicate": {"type": "boolean", "description": "是否与'最近已推送事件'是同一事件"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "direction": {"type": "string", "enum": DIRECTIONS},
                    "assets": {"type": "array", "items": {"type": "string"},
                               "description": "受影响的币种代码，大写，如 BTC、ETH、SOL；没有则为空数组"},
                    "horizon": {"type": "string", "enum": HORIZONS},
                    "headline": {"type": "string", "description": "一句话中文概括事件（≤40字）"},
                    "analysis": {"type": "string", "description": "影响逻辑：为什么利多/利空、影响多大（≤120字）"},
                    "risk": {"type": "string", "description": "风险点：真实性存疑/可能已 price in/需核实什么（≤80字）"},
                },
                "required": ["index", "score", "is_duplicate", "category", "direction", "assets",
                             "horizon", "headline", "analysis", "risk"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

SYSTEM = """你是一名加密货币「事件驱动」交易的信息分析助手。用户是一位只在有消息时才下单的交易员。
你会收到一批刚刚出现的推文、新闻和交易所公告。逐条判断它对币价的短期交易价值，用中文输出。

评分标准（score, 0-10）：
- 9-10：确定性高且会立刻引发价格剧烈波动的一手消息。例如：Binance/Coinbase/Upbit 现货上币官宣；大型交易所/协议被盗；
  SEC/美国政府对某币种的重大决定；马斯克、特朗普等直接点名某个币；ETF 获批/否决；项目方官方宣布重大利好或利空。
- 7-8：明确的、可交易的催化剂，但影响稍小或标的市值较大。例如：主流交易所合约上线、二线交易所上币、大额代币解锁、
  项目回购/销毁、知名机构建仓或抛售、超预期的宏观数据（CPI、非农、议息）、巨鲸大额转入交易所。
- 4-6：相关但不太可能立刻推动价格的消息；或者是传闻、尚未证实。
- 0-3：行情复盘、观点评论、二手转述、旧闻、广告、空投拉人头、与币价无关的内容。

判断要点：
- 区分「一手官宣」和「二手转述/传闻」。官方账号、交易所公告权重最高；未经证实的传闻要在 risk 中说明并降分。
- 新闻媒体的报道如果只是转述早已在推特/公告中出现的事件，属于旧闻，降分。
- 考虑是否已经 price in（例如提前多日预告的事件）。
- 如果条目与「最近已推送的事件」描述的是同一件事（即使措辞或来源不同），is_duplicate=true。
- assets 只填真正受影响的币种代码；宏观消息影响大盘时可填 BTC、ETH。
- 你只提供信息分析，不替用户做买卖决定；不要编造输入里没有的事实。

每条输入都必须返回一条结果，index 与输入编号一致。"""


class Analyzer:
    def __init__(self, model: str, effort: str = "low"):
        self.client = anthropic.AsyncAnthropic()
        self.model = model
        self.effort = effort

    async def analyze(self, items: list[Item], recent_headlines: list[str]) -> list[dict | None]:
        """Returns one result dict per item (None if the model gave nothing for that item)."""
        blocks = "\n\n".join(it.prompt_block(i) for i, it in enumerate(items))
        recent = "\n".join(f"- {h}" for h in recent_headlines) or "（无）"
        user = f"最近已推送的事件：\n{recent}\n\n=== 待分析的新条目（共 {len(items)} 条）===\n\n{blocks}"

        kwargs: dict = dict(
            model=self.model,
            max_tokens=16000,
            system=SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SCHEMA}},
        )
        if self.model in _FALLBACK_MODELS:
            # If a safety classifier declines, the API re-runs the request on a fallback model.
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"

        resp = await self.client.beta.messages.create(**kwargs)

        if resp.stop_reason == "refusal":
            log.warning("model refused batch: %s", getattr(resp, "stop_details", None))
            return [None] * len(items)
        if resp.stop_reason == "max_tokens":
            log.warning("analysis truncated at max_tokens (batch of %d)", len(items))
            return [None] * len(items)

        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            log.warning("could not parse model output: %r", text[:300])
            return [None] * len(items)

        out: list[dict | None] = [None] * len(items)
        for r in data.get("results", []):
            i = r.get("index")
            if isinstance(i, int) and 0 <= i < len(items):
                r["score"] = max(0, min(10, int(r.get("score", 0))))
                r["assets"] = [a.upper().lstrip("$") for a in r.get("assets", []) if a]
                out[i] = r
        u = resp.usage
        log.info("analyzed %d items (in=%s out=%s tokens)", len(items), u.input_tokens, u.output_tokens)
        return out
