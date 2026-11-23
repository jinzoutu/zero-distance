"""各 agent 的「大脑」：Claude（真实）和 Mock（脚本回放）两套实现，接口完全一样。

引擎只调用 verify / assess / write / before_step 四个方法，不关心背后是谁。
这就是「模拟模式不是假界面」的关键：替换的只有这一层，其余全是真代码。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from typing import Callable

from .engine import StepError, Task

log = logging.getLogger(__name__)

Emit = Callable[[str], None]

VERDICTS = ["confirmed", "likely", "unverified", "conflicting", "false"]
DIRECTIONS = ["利多", "利空", "中性", "不确定"]
MAGNITUDES = ["高", "中", "低"]
HORIZONS = ["即时(分钟级)", "短线(小时级)", "中线(天级以上)"]
PRIORITIES = ["P0", "P1", "P2"]

# 注意 reasoning 放在第一个：模型按 schema 顺序输出，我们就能边收边把推理过程流给前端
VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string", "description": "中文核查过程，3-6 句，说明比对了哪些来源、发现了什么"},
        "verdict": {"type": "string", "enum": VERDICTS},
        "confidence": {"type": "number", "description": "0 到 1 之间，消息属实的把握"},
        "primary_sources": {"type": "array", "items": {"type": "string"}, "description": "一手来源（官方账号/公告）"},
        "conflicts": {"type": "array", "items": {"type": "string"}, "description": "来源之间互相矛盾的地方"},
        "open_questions": {"type": "array", "items": {"type": "string"}, "description": "还需要核实什么"},
    },
    "required": ["reasoning", "verdict", "confidence", "primary_sources", "conflicts", "open_questions"],
    "additionalProperties": False,
}

ASSESS_SCHEMA = {
    "type": "object",
    "properties": {
        "reasoning": {"type": "string", "description": "中文影响分析，3-5 句"},
        "direction": {"type": "string", "enum": DIRECTIONS},
        "assets": {"type": "array", "items": {"type": "string"}, "description": "受影响币种代码，大写"},
        "magnitude": {"type": "string", "enum": MAGNITUDES},
        "horizon": {"type": "string", "enum": HORIZONS},
        "priority": {"type": "string", "enum": PRIORITIES,
                     "description": "P0=会立刻剧烈影响价格的一手消息；P1=可交易但影响较小；P2=不值得打扰"},
        "risk": {"type": "string", "description": "风险点：可能已 price in / 需要注意什么（≤60字）"},
    },
    "required": ["reasoning", "direction", "assets", "magnitude", "horizon", "priority", "risk"],
    "additionalProperties": False,
}

VERIFY_SYSTEM = """你是加密市场资讯的「核查员」。你会收到一条触发消息，以及系统在本地资讯库里找到的相关消息。
任务：判断触发消息是否属实。
- 区分一手来源（项目方/交易所官方账号、官方公告）和二手转述（快讯号、媒体）。
- 多个快讯号转述同一个源头，只算一个独立来源。
- 找出来源之间的矛盾（金额、时间、主体不一致；官方否认）。
- 只依据输入里的内容，不要编造输入里没有的事实。相关消息太少时如实说明，降低置信度。
verdict：confirmed=有一手来源证实；likely=多个独立来源一致但缺一手确认；unverified=只有单一来源；
conflicting=来源互相矛盾；false=有一手来源否认。"""

ASSESS_SYSTEM = """你是加密市场的「分析师」。根据触发消息、相关消息和核查结论，评估这件事对币价的影响。
- 核查结论不是 confirmed 时，要在分析里体现不确定性，优先级不应高于 P1。
- 考虑是否已经 price in（例如已在其他交易所上线、提前多日预告）。
- 你只提供信息分析，不给买卖建议。"""

WRITE_SYSTEM = """你是「主笔」。把研究结果写成一条给交易员看的中文简报，总长不超过 180 字。格式：
第一行：一句话标题（不加 #）
然后 3 行，分别以「证据：」「影响：」「风险：」开头。
不要编造输入里没有的事实；核查未证实时，标题里要写明「传闻」或「待证实」。"""


def _fmt_item(i: int, r: dict, ref: float) -> str:
    dt = int(r.get("published", ref) - ref)
    when = f"{abs(dt) // 60} 分钟{'前' if dt <= 0 else '后'}"
    return f"[{i}] {r.get('source', '')}（{r.get('kind', '')}，比触发消息早/晚：{when}）\n{(r.get('text') or '')[:600]}"


def _context(t: Task, related: list[dict], verify: dict | None = None, assess: dict | None = None) -> str:
    it = t.item
    parts = [f"触发消息：\n来源={it.get('source', '')} 类型={it.get('kind', '')}\n{it.get('text', '')[:1500]}"]
    if it.get("note"):
        parts.append(f"来源说明：{it['note']}")
    ref = it.get("published", time.time())
    parts.append("相关消息（本地资讯库检索，±6 小时）：\n" +
                 ("\n\n".join(_fmt_item(i, r, ref) for i, r in enumerate(related)) if related else "（没有找到）"))
    if verify is not None:
        parts.append("核查结论：" + json.dumps({k: v for k, v in verify.items() if k != "reasoning"}, ensure_ascii=False))
    elif t.step("verify").status == "skipped":
        parts.append("核查结论：核查步骤被用户跳过，消息未经验证。")
    if assess is not None:
        parts.append("影响评估：" + json.dumps({k: v for k, v in assess.items() if k != "reasoning"}, ensure_ascii=False))
    return "\n\n".join(parts)


def partial_string_field(buf: str, name: str) -> str:
    """从一段还没收完的 JSON 里，抠出某个字符串字段目前已经生成的部分。"""
    m = re.search(r'"%s"\s*:\s*"' % re.escape(name), buf)
    if not m:
        return ""
    i, out, n = m.end(), [], len(buf)
    while i < n:
        c = buf[i]
        if c == '"':
            break
        if c == "\\":
            if i + 1 >= n:
                break  # 转义符还没收完整，等下一段
            nxt = buf[i + 1]
            if nxt == "u":
                if i + 6 > n:
                    break
                try:
                    out.append(chr(int(buf[i + 2:i + 6], 16)))
                except ValueError:
                    pass
                i += 6
                continue
            out.append({"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/"}.get(nxt, nxt))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


# ===================================================================== Claude
class ClaudeLLM:
    mode = "claude"
    collect_pause = 0.05

    def __init__(self, model: str, effort: str = "low"):
        import anthropic

        self.anthropic = anthropic
        # max_retries=0：关掉 SDK 的静默重试，由引擎来重试 —— 这样每次重试都能显示在时间线上
        self.client = anthropic.AsyncAnthropic(max_retries=0, timeout=120)
        self.model = model
        self.effort = effort

    async def before_step(self, t: Task, step) -> None:
        return None

    def _kwargs(self, system: str, user: str, max_tokens: int, schema: dict | None) -> dict:
        oc: dict = {"effort": self.effort}
        if schema:
            oc["format"] = {"type": "json_schema", "schema": schema}
        kw: dict = dict(model=self.model, max_tokens=max_tokens, system=system,
                        messages=[{"role": "user", "content": user}], output_config=oc)
        if self.model in {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}:
            # 安全分类器拒绝时，由 API 在服务端换一个模型重跑这次请求
            kw["betas"] = ["server-side-fallback-2026-07-01"]
            kw["fallbacks"] = "default"
        return kw

    async def _call(self, system: str, user: str, emit: Emit, schema: dict | None, max_tokens: int):
        a = self.anthropic
        buf, sent = "", 0
        try:
            async with self.client.beta.messages.stream(**self._kwargs(system, user, max_tokens, schema)) as stream:
                async for text in stream.text_stream:
                    buf += text
                    if schema:
                        r = partial_string_field(buf, "reasoning")
                        if len(r) > sent:
                            emit(r[sent:])
                            sent = len(r)
                    else:
                        emit(text)
                msg = await stream.get_final_message()
        # 从最具体的异常往下接，每一类对应设计文档 4.1 的一行
        except a.AuthenticationError as e:
            raise StepError("auth", "Claude API key 无效或缺失", retryable=False,
                            hint="检查 .env 里的 ANTHROPIC_API_KEY，修好后点「重试」", raw=str(e))
        except a.PermissionDeniedError as e:
            raise StepError("auth", "这个 key 没有权限使用该模型", retryable=False, hint="检查账号权限或换模型", raw=str(e))
        except a.RateLimitError as e:
            ra = e.response.headers.get("retry-after") if e.response is not None else None
            raise StepError("rate_limit", "模型接口限流", retryable=True, retry_after=float(ra) if ra else None, raw=str(e))
        except a.BadRequestError as e:
            raise StepError("bad_request", "请求被模型接口拒绝", retryable=False, hint="多半是配置问题，看原始错误", raw=str(e))
        except a.APITimeoutError as e:
            raise StepError("timeout", "调用模型超时", retryable=True, raw=str(e))
        except a.APIConnectionError as e:
            raise StepError("network", "连不上模型接口", retryable=True, raw=str(e))
        except a.APIStatusError as e:
            code = "overloaded" if e.status_code == 529 else "upstream"
            raise StepError(code, "模型服务暂时不可用" if e.status_code >= 500 else f"模型接口返回 {e.status_code}",
                            retryable=e.status_code >= 500, raw=str(e))
        usage = {"input": msg.usage.input_tokens, "output": msg.usage.output_tokens}
        if msg.stop_reason == "refusal":
            raise StepError("refusal", "模型拒绝处理这条内容", retryable=False, hint="可以跳过这一步，或取消任务",
                            raw=str(getattr(msg, "stop_details", "") or ""))
        if msg.stop_reason == "max_tokens":
            raise StepError("bad_output", "模型输出被截断", retryable=True)
        # 以最终消息为准（流式文本只是给人看的）：发生服务端 fallback 时流里可能有被丢弃的半截
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return text, usage

    async def _json(self, system: str, user: str, schema: dict, emit: Emit):
        text, usage = await self._call(system, user, emit, schema, 8000)
        try:
            return json.loads(text), usage
        except json.JSONDecodeError:
            raise StepError("bad_output", "模型输出无法解析", retryable=True, raw=text[:300])

    async def verify(self, t: Task, related: list[dict], emit: Emit):
        return await self._json(VERIFY_SYSTEM, _context(t, related), VERIFY_SCHEMA, emit)

    async def assess(self, t: Task, related: list[dict], verify: dict | None, emit: Emit):
        return await self._json(ASSESS_SYSTEM, _context(t, related, verify), ASSESS_SCHEMA, emit)

    async def write(self, t: Task, related: list[dict], verify: dict | None, assess: dict | None, emit: Emit):
        _, usage = await self._call(WRITE_SYSTEM, _context(t, related, verify, assess), emit, None, 2000)
        return usage


# ===================================================================== Mock
class MockLLM:
    """按打字速度回放预写的脚本。演示场景有专门的剧本（含故障注入），其他消息用模板生成。"""

    mode = "mock"
    model = "模拟回放"

    def __init__(self, speed: float | None = None):
        self.speed = speed or float(os.environ.get("DEMO_SPEED", "1"))
        self.collect_pause = 0.35 / self.speed
        self._faults_done: set[tuple[str, str, int]] = set()
        self._rechecked: set[tuple[str, int]] = set()
        self.store = None  # 由 build_engine 设置：重新核查时把「新出现的证据」写进资讯库

    def _script(self, t: Task) -> dict:
        from .demo import SCENARIOS

        sc = SCENARIOS.get(t.item.get("scenario", ""))
        if not sc:
            return {}
        # 重新核查时使用第二套剧本（模拟「过了一会儿，新证据出来了」）
        return sc.get("recheck", sc) if t.rechecks and sc.get("recheck") else sc

    async def before_step(self, t: Task, step) -> None:
        await asyncio.sleep(0.4 / self.speed)  # 模拟 agent 启动
        sc = self._script(t)
        if step.id == "collect" and t.rechecks and (t.id, t.rechecks) not in self._rechecked and self.store:
            from .demo import SCENARIOS, scenario_items

            self._rechecked.add((t.id, t.rechecks))
            if SCENARIOS.get(t.item.get("scenario", ""), {}).get("recheck"):
                for it in scenario_items(t.item["scenario"], rechecking=True)[0]:
                    self.store.save_item(it)
        plan = (sc.get("faults") or {}).get(step.id) or []
        # faults 是这一步每次尝试的故障列表；None 表示这次成功。每个任务每次运行只注入一次
        key = (t.id, step.id, step.attempts)
        if step.attempts <= len(plan) and plan[step.attempts - 1] and key not in self._faults_done:
            self._faults_done.add(key)
            f = plan[step.attempts - 1]
            await asyncio.sleep(f.get("after", 1.0) / self.speed)
            raise StepError(f["code"], f["message"], retryable=f["retryable"], hint=f.get("hint", ""),
                            retry_after=f.get("retry_after"), raw=f.get("raw", ""))

    async def _type(self, text: str, emit: Emit) -> None:
        i = 0
        while i < len(text):
            n = random.randint(2, 6)
            emit(text[i:i + n])
            i += n
            await asyncio.sleep(random.uniform(0.03, 0.07) / self.speed)

    @staticmethod
    def _tokens(text: str, related: list[dict]) -> dict:
        return {"input": 600 + sum(len(r.get("text") or "") for r in related) // 2, "output": len(text) * 2}

    async def verify(self, t: Task, related: list[dict], emit: Emit):
        out = dict(self._script(t).get("verify") or self._generic_verify(t, related))
        await self._type(out["reasoning"], emit)
        return out, self._tokens(out["reasoning"], related)

    async def assess(self, t: Task, related: list[dict], verify: dict | None, emit: Emit):
        out = dict(self._script(t).get("assess") or self._generic_assess(t, verify))
        if verify is None and out.get("priority") == "P0":
            out["priority"] = "P1"
        await self._type(out["reasoning"], emit)
        return out, self._tokens(out["reasoning"], related)

    async def write(self, t: Task, related: list[dict], verify: dict | None, assess: dict | None, emit: Emit):
        brief = self._script(t).get("brief") or self._generic_brief(t, verify, assess)
        if verify is None and "待证实" not in brief:
            brief = "【待证实】" + brief
        await self._type(brief, emit)
        return self._tokens(brief, related)

    # ---- 非演示消息：模板生成（会明确告诉用户这是模拟结果）
    @staticmethod
    def _generic_verify(t: Task, related: list[dict]) -> dict:
        srcs = sorted({r["source"] for r in related})
        official = t.item.get("kind") == "exchange"
        if official:
            verdict, conf = "confirmed", 0.9
        elif len(srcs) >= 2:
            verdict, conf = "likely", 0.7
        else:
            verdict, conf = "unverified", 0.4
        return {
            "reasoning": f"（模拟模式：以下为模板生成，不是真实分析）触发消息来自 {t.item.get('source', '未知来源')}"
                         f"{'，是交易所官方公告，属于一手来源' if official else ''}。本地资讯库里找到 {len(related)} 条相关消息，"
                         f"来自 {len(srcs)} 个来源{('：' + '、'.join(srcs[:3])) if srcs else ''}。"
                         f"{'来源数量不足，无法交叉验证。' if len(srcs) < 2 and not official else '各来源描述基本一致。'}",
            "verdict": verdict, "confidence": conf,
            "primary_sources": [t.item.get("source", "")] if official else [],
            "conflicts": [], "open_questions": [] if official else ["是否有官方账号确认"],
        }

    @staticmethod
    def _generic_assess(t: Task, verify: dict | None) -> dict:
        assets = re.findall(r"\$([A-Z]{2,10})|\(([A-Z]{2,10})\)", t.item.get("text", ""))
        assets = [a or b for a, b in assets][:3]
        strong = bool(verify and verify["verdict"] == "confirmed")
        return {
            "reasoning": "（模拟模式：模板生成）" + ("一手来源已证实，" if strong else "消息尚未充分证实，") +
                         (f"可能影响 {'、'.join(assets)}。" if assets else "没有识别到明确受影响的币种。") +
                         "模拟模式不判断方向，实际使用时由 Claude 评估。",
            "direction": "不确定", "assets": assets, "magnitude": "中" if strong else "低",
            "horizon": "短线(小时级)", "priority": "P1" if strong else "P2",
            "risk": "模拟结果，仅用于演示流程",
        }

    @staticmethod
    def _generic_brief(t: Task, verify: dict | None, assess: dict | None) -> str:
        head = re.sub(r"\s+", " ", t.item.get("text", ""))[:40]
        v = verify or {}
        return (f"{head}\n证据：{v.get('verdict', '未核实')}，置信度 {v.get('confidence', 0):.0%}（模拟）\n"
                f"影响：{(assess or {}).get('direction', '不确定')}，{(assess or {}).get('priority', 'P2')}\n"
                f"风险：这是模拟模式生成的简报，配置 ANTHROPIC_API_KEY 后由 Claude 撰写")
