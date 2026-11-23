"""演示场景：没有任何 API key 也能完整演示 AI 研究员的四条典型路径。

注入一个场景 = 先把「相关消息」写进资讯库（搜集员会真的检索到它们），
再把「触发消息」当作一条新消息送进资讯流 —— 和真实消息走完全相同的代码路径。
所有币种、项目都是虚构的。
"""
from __future__ import annotations

import asyncio
import random
import uuid
from datetime import datetime, timedelta, timezone

from ..models import Item
from ..sources.base import Source

NOTE = "演示数据（虚构）"

SCENARIOS: dict[str, dict] = {
    # ---------------------------------------------------------------- 1. 理想路径 + 人工确认
    "listing": {
        "label": "上币公告",
        "desc": "证据充分 → P0 → 请你确认推送（可改简报，5 秒可撤销）",
        "trigger": {"kind": "exchange", "source": "Binance 新币上线",
                    "text": "Binance Will List Zkline (ZKLN) with Seed Tag Applied. Trading opens at 2026-11-23 10:00 (UTC).",
                    "terms": ["ZKLN", "Zkline"]},
        "related": [
            (-3, "tweet", "@binance", "#Binance will list Zkline $ZKLN with Seed Tag applied. Details 👇"),
            (-2, "tweet", "@WuBlockchain", "币安宣布将上线 Zkline (ZKLN)，并添加种子标签，10:00 开放现货交易。"),
            (-95, "tweet", "@lookonchain", "Zkline team wallet deposited 12M $ZKLN ($4.1M) to #Binance 2 hours ago."),
            (-300, "exchange", "Bybit 公告", "Bybit will launch ZKLNUSDT Perpetual Contract with up to 25x leverage."),
        ],
        "verify": {
            "reasoning": "触发消息是 Binance 官方新币上线公告，属于一手来源。@binance 官方推特同步发布了相同内容，时间、标签一致。"
                         "@WuBlockchain 是中文转述，不算独立来源。@lookonchain 显示项目方 2 小时前向 Binance 充值 1200 万 ZKLN，"
                         "与上币准备吻合。没有发现矛盾信息。",
            "verdict": "confirmed", "confidence": 0.96,
            "primary_sources": ["Binance 新币上线公告", "@binance"],
            "conflicts": [], "open_questions": ["种子标签对首日流动性的影响"],
        },
        "assess": {
            "reasoning": "Binance 现货上币历史上通常带来短时大幅波动，属于即时催化剂。但 ZKLN 昨日已在 Bybit 上线永续合约，"
                         "部分预期可能已经反映在价格里。项目方大额充值交易所意味着开盘可能有抛压。",
            "direction": "利多", "assets": ["ZKLN"], "magnitude": "高", "horizon": "即时(分钟级)", "priority": "P0",
            "risk": "已在 Bybit 合约上线，部分 price in；项目方充值 1200 万枚，开盘或有抛压",
        },
        "brief": "Binance 官宣上线 ZKLN 现货（种子标签），10:00 开盘\n"
                 "证据：Binance 公告 + 官方推特双一手来源，链上见项目方预充值\n"
                 "影响：利多，即时级别，P0\n"
                 "风险：Bybit 合约已先上线，部分 price in；项目方充值 1200 万枚或带来开盘抛压",
    },
    # ---------------------------------------------------------------- 2. 证据冲突 → 重新核查
    "rumor": {
        "label": "被盗传闻",
        "desc": "来源矛盾 → 问你 → 选「重新核查」→ 新证据出现 → 自动完成",
        "trigger": {"kind": "tweet", "source": "@WatcherGuru",
                    "text": "JUST IN: Lumen Bridge reportedly exploited for $40 million 🚨", "terms": ["Lumen"]},
        "related": [
            (-4, "tweet", "@PeckShieldAlert", "#PeckShieldAlert We're seeing abnormal outflows from Lumen Bridge contract, ~$3.1M so far."),
            (-1, "tweet", "@LumenBridge", "We are aware of reports regarding the bridge. Our team is investigating. Will share updates."),
        ],
        "verify": {
            "reasoning": "触发消息来自快讯号 @WatcherGuru，是二手转述，未注明来源。安全公司 @PeckShieldAlert 监测到异常流出，"
                         "但金额约 310 万美元，与「4000 万」相差一个数量级。Lumen Bridge 官方只表示「正在调查」，没有确认被盗。"
                         "被盗事件属实的可能性较高，但金额存在明显冲突。",
            "verdict": "conflicting", "confidence": 0.45,
            "primary_sources": [],
            "conflicts": ["金额：@WatcherGuru 称 4000 万美元，@PeckShieldAlert 监测到约 310 万美元",
                          "官方 @LumenBridge 仅称「正在调查」，未确认被盗"],
            "open_questions": ["官方是否确认被盗及金额", "跨链桥是否已暂停"],
        },
        "assess": {
            "reasoning": "如果属实，跨链桥被盗通常对相关代币构成利空，但目前金额不确定，影响量级无法判断。"
                         "在核查结论冲突的情况下，优先级不应高于 P1。",
            "direction": "利空", "assets": ["LUMEN"], "magnitude": "中", "horizon": "即时(分钟级)", "priority": "P1",
            "risk": "金额可能被夸大十倍以上，按传闻交易风险很高",
        },
        "brief": "【传闻】Lumen Bridge 疑似被攻击，金额说法不一\n"
                 "证据：快讯称 4000 万美元，安全公司监测约 310 万；官方仅称调查中\n"
                 "影响：若属实利空 LUMEN，量级待定，P1\n"
                 "风险：金额可能被夸大，等待官方确认",
        "recheck": {
            "related_more": [
                (0, "tweet", "@LumenBridge", "Update: an exploit affected one liquidity pool (~$3.1M). Bridge is paused. "
                                            "All other funds are safe. A full post-mortem will follow."),
            ],
            "verify": {
                "reasoning": "重新检索后找到 Lumen Bridge 官方更新：确认一个流动性池被攻击，损失约 310 万美元，跨链桥已暂停。"
                             "这与 @PeckShieldAlert 的监测金额一致，@WatcherGuru 的「4000 万」不实。事件本身已被一手来源证实。",
                "verdict": "confirmed", "confidence": 0.9,
                "primary_sources": ["@LumenBridge 官方更新"],
                "conflicts": ["@WatcherGuru 报道的 4000 万美元与官方 310 万不符（已以官方为准）"],
                "open_questions": ["攻击细节与赔付方案"],
            },
            "assess": {
                "reasoning": "官方确认损失约 310 万美元且已暂停跨链桥，损失规模有限。对 LUMEN 是中等利空，"
                             "传闻阶段的恐慌可能已经过度反应。",
                "direction": "利空", "assets": ["LUMEN"], "magnitude": "中", "horizon": "短线(小时级)", "priority": "P1",
                "risk": "传闻阶段已有恐慌，官方澄清后可能反弹",
            },
            "brief": "Lumen Bridge 官方确认被攻击，损失约 310 万美元，跨链桥已暂停\n"
                     "证据：官方更新与 PeckShield 监测金额一致；「4000 万」说法不实\n"
                     "影响：利空 LUMEN，中等，短线，P1\n"
                     "风险：传闻阶段已过度恐慌，澄清后或有反弹",
        },
    },
    # ---------------------------------------------------------------- 3. 限流 → 自动重试 → 自动完成
    "macro": {
        "label": "宏观数据",
        "desc": "分析师连续被限流 → 可见的退避重试 → 自动恢复 → P1 自动推送",
        "trigger": {"kind": "tweet", "source": "@DeItaone",
                    "text": "*US OCT CORE CPI RISES 0.2% M/M; EST. 0.3%", "terms": ["CPI"]},
        "related": [
            (-1, "tweet", "@tier10k", "[DJ] US Core CPI +0.2% M/M in October, below 0.3% expected"),
            (-0.5, "news", "CoinDesk", "Bitcoin Ticks Up After Softer-Than-Expected CPI Print"),
        ],
        "faults": {
            "assess": [
                {"code": "rate_limit", "message": "模型接口限流", "retryable": True, "retry_after": 4,
                 "raw": "429 rate_limit_error: Number of request tokens has exceeded your per-minute rate limit"},
                {"code": "overloaded", "message": "模型服务暂时不可用", "retryable": True, "retry_after": 6,
                 "raw": "529 overloaded_error: Overloaded"},
            ],
        },
        "verify": {
            "reasoning": "@DeItaone 与 @tier10k 是两个独立的快讯源，均报道 10 月核心 CPI 环比 +0.2%，低于预期 0.3%。"
                         "CoinDesk 报道了市场反应。数值一致，属于官方数据的快速转述。",
            "verdict": "likely", "confidence": 0.86,
            "primary_sources": [], "conflicts": [], "open_questions": ["BLS 官方发布原文"],
        },
        "assess": {
            "reasoning": "核心 CPI 低于预期，降息预期升温，对 BTC、ETH 等风险资产短线利多。"
                         "数据公布时间是预先知道的，市场已有准备，影响中等。",
            "direction": "利多", "assets": ["BTC", "ETH"], "magnitude": "中", "horizon": "短线(小时级)", "priority": "P1",
            "risk": "单月数据，需结合后续非农与美联储表态",
        },
        "brief": "美国 10 月核心 CPI 环比 +0.2%，低于预期 0.3%\n"
                 "证据：两个独立快讯源数值一致，CoinDesk 报道 BTC 走高\n"
                 "影响：利多 BTC/ETH，短线，P1\n"
                 "风险：单月数据，需看后续非农与美联储表态",
    },
    # ---------------------------------------------------------------- 4. 不可重试的失败 → 跳过 → 问人
    "outage": {
        "label": "核查故障",
        "desc": "核查员认证失败（不可重试）→ 失败卡说明原因 → 你选重试或跳过",
        "trigger": {"kind": "tweet", "source": "@tier10k",
                    "text": "Upbit to list Fluxion (FLUX) on KRW market — sources", "terms": ["FLUX", "Fluxion"]},
        "related": [
            (-6, "tweet", "@WuBlockchain", "据社区消息，Upbit 或将上线 Fluxion (FLUX)，尚未见官方公告。"),
        ],
        "faults": {
            "verify": [
                {"code": "auth", "message": "X API 认证失败（搜索原推时）", "retryable": False, "after": 2.5,
                 "hint": "检查 .env 里的 X_BEARER_TOKEN；修好后点「重试」。也可以「跳过核查」用已有资料继续，结论会标为未核实",
                 "raw": "401 Unauthorized: {\"title\":\"Unauthorized\",\"type\":\"about:blank\",\"status\":401}"},
            ],
        },
        "verify": {
            "reasoning": "触发消息来自 @tier10k，注明「sources」即消息来源不公开。@WuBlockchain 同样是社区传闻，未见 Upbit 官方公告。"
                         "两个来源可能是同一源头。无法证实。",
            "verdict": "unverified", "confidence": 0.35,
            "primary_sources": [], "conflicts": ["两条消息都没有官方出处"],
            "open_questions": ["Upbit 官方公告是否发布"],
        },
        "assess": {
            "reasoning": "Upbit 韩元市场上币对小市值币影响很大，但目前仅为传闻。若属实为即时利多。",
            "direction": "利多", "assets": ["FLUX"], "magnitude": "高", "horizon": "即时(分钟级)", "priority": "P1",
            "risk": "未经证实的上币传闻常被用来拉盘出货",
        },
        "brief": "【待证实】传 Upbit 将在韩元市场上线 FLUX\n"
                 "证据：仅快讯号与社区传闻，未见 Upbit 官方公告\n"
                 "影响：若属实为即时利多，P1\n"
                 "风险：上币传闻常被用于拉盘出货，等官方公告",
    },
}

FILLERS = [
    ("news", "CoinDesk", "Ether Funds See Third Straight Day of Inflows"),
    ("tweet", "@lookonchain", "A whale withdrew 2,400 $ETH ($8.6M) from #Kraken in the past hour."),
    ("tweet", "@WuBlockchain", "某矿企披露 10 月产出 712 枚 BTC，持仓增至 1.9 万枚。"),
    ("news", "PANews", "以太坊基金会发布季度研发更新，聚焦数据可用性扩容。"),
    ("tweet", "@whale_alert", "🚨 1,200 #BTC transferred from unknown wallet to #Coinbase"),
]


def _mk(kind: str, source: str, text: str, published: datetime, scenario: str, fresh: bool) -> Item:
    return Item(uid=f"demo:{scenario}:{uuid.uuid4().hex[:8]}", kind=kind, source=source, text=text,
                published_at=published, extra={"note": NOTE, "fresh": fresh})


def scenario_items(name: str, rechecking: bool = False) -> tuple[list[Item], Item | None]:
    """返回 (相关消息, 触发消息)。"""
    sc = SCENARIOS[name]
    now = datetime.now(timezone.utc)
    if rechecking:
        rel = [_mk(k, s, t, now + timedelta(minutes=m), name, False) for m, k, s, t in sc["recheck"]["related_more"]]
        return rel, None
    rel = [_mk(k, s, t, now + timedelta(minutes=m), name, False) for m, k, s, t in sc["related"]]
    tr = sc["trigger"]
    trig = _mk(tr["kind"], tr["source"], tr["text"], now, name, True)
    trig.extra.update(terms=tr["terms"], scenario=name)
    return rel, trig


class DemoFeed(Source):
    """--demo 模式下的资讯源：偶尔吐一条普通消息，让资讯流不至于空着。"""

    name = "demo-feed"

    def __init__(self, http, store, interval: float = 25):
        super().__init__(http, store)
        self.interval = interval

    async def poll(self) -> list[Item]:
        kind, src, text = random.choice(FILLERS)
        return [Item(uid=f"demo:fill:{uuid.uuid4().hex[:8]}", kind=kind, source=src, text=text,
                     extra={"note": NOTE})]


async def autoplay(inject, delay: float = 4, gap: float = 18) -> None:
    """--demo 启动后自动依次播放四个场景。"""
    await asyncio.sleep(delay)
    for name in ("listing", "macro", "rumor", "outage"):
        inject(name)
        await asyncio.sleep(gap)


def scenario_menu() -> list[dict]:
    return [{"id": k, "label": v["label"], "desc": v["desc"]} for k, v in SCENARIOS.items()]

