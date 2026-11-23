"""AI 研究员：把一条重要消息变成一个多步研究任务，并把整个过程实时广播给浏览器。

读代码的顺序建议：
1. Task / Step     —— 数据长什么样（前端 types 里有一一对应的类型）
2. ResearchEngine.create / _worker / _run / _run_step —— 一个任务怎么跑完
3. _exec_*         —— 每个 agent 具体做什么
4. act             —— 人能对任务做什么（审批、重试、跳过、撤销、取消）
5. _emit / replay  —— 事件怎么推到浏览器、断线怎么补发
设计取舍写在 docs/ai-researcher-design.md。
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from ..models import Item
from ..store import Store

log = logging.getLogger(__name__)

# (id, agent 名, 这一步做什么)
STEP_DEFS = [
    ("collect", "搜集员", "搜集相关消息"),
    ("verify", "核查员", "交叉验证"),
    ("assess", "分析师", "影响评估"),
    ("write", "主笔", "撰写简报"),
    ("gate", "审批闸门", "推送决策"),
    ("publish", "推送员", "推送 / 存档"),
]
STEP_INDEX = {s[0]: i for i, s in enumerate(STEP_DEFS)}
SKIPPABLE = {"collect", "verify", "assess"}
ACTIVE = {"queued", "scheduled", "running", "waiting_human"}


class StepError(Exception):
    """一次步骤失败。code 决定界面文案和能不能自动重试，见设计文档 4.1。"""

    def __init__(self, code: str, message: str, *, retryable: bool, hint: str = "",
                 retry_after: float | None = None, raw: str = ""):
        super().__init__(message)
        self.code, self.message, self.retryable, self.hint = code, message, retryable, hint
        self.retry_after, self.raw = retry_after, raw

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "retryable": self.retryable,
                "hint": self.hint, "raw": self.raw[:500]}


@dataclass
class Step:
    id: str
    agent: str
    label: str
    status: str = "pending"  # pending|running|retrying|waiting|done|failed|skipped|cancelled
    started: float | None = None
    finished: float | None = None
    attempts: int = 0
    text: str = ""  # 流式输出：推理过程 / 简报正文
    output: dict | None = None  # 结构化结果
    retry_at: float | None = None
    error: dict | None = None


@dataclass
class Task:
    id: str
    title: str
    item: dict  # 触发消息（Item.to_dict() 的形状）
    reason: str  # 为什么启动："自动：命中关键词 hack" / "手动发起" / "演示场景"
    mode: str  # "claude" | "mock"
    status: str = "queued"  # queued|scheduled|running|waiting_human|done|failed|cancelled
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    steps: list[Step] = field(default_factory=list)
    logs: list[dict] = field(default_factory=list)  # 时间线：{ts, step, level, msg}
    human: dict | None = None  # 当前等待人回答的问题
    error: dict | None = None  # 失败信息（含 step、skippable）
    result: dict | None = None  # 最终结果：{outcome: pushed|archived, channel, brief, ...}
    usage: dict = field(default_factory=lambda: {"input": 0, "output": 0, "cost": 0.0})
    resume_from: int = 0
    not_before: float | None = None  # scheduled 状态：何时重新入队
    rechecks: int = 0
    rev: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        d = dict(d)
        d["steps"] = [Step(**s) for s in d.get("steps", [])]
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def step(self, sid: str) -> Step:
        return self.steps[STEP_INDEX[sid]]


# 价格（美元 / 百万 token），用于在状态栏显示大致花费
PRICES = {"claude-opus-5-5": (4, 20), "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.1, 0.5),
          "claude-fable-5-2": (8, 40), "claude-opus-5": (5, 25)}

_TICKER = re.compile(r"\$([A-Z][A-Z0-9]{1,9})\b|\(([A-Z][A-Z0-9]{1,9})\)")
_WORD = re.compile(r"\b[A-Z][a-zA-Z]{3,}\b")
_STOP = {"Will", "With", "Just", "Breaking", "Today", "This", "That", "From", "Applied", "Seed", "Reportedly",
         "Spot", "Trading", "Notice", "Binance", "Coinbase", "Bybit", "Federal", "Board", "Announces"}


def extract_terms(item: dict) -> list[str]:
    """从触发消息里抽检索词：币种代码优先，其次是专有名词。"""
    if item.get("terms"):
        return list(item["terms"])
    text = item.get("text", "")
    terms: list[str] = []
    for a, b in _TICKER.findall(text):
        t = a or b
        if t not in terms:
            terms.append(t)
    for w in _WORD.findall(text):
        if w not in _STOP and w not in terms:
            terms.append(w)
    return terms[:5]


class ResearchEngine:
    def __init__(self, store: Store, llm: Any, cfg: dict, publisher: Callable[[str], bool] | None = None):
        self.store, self.llm, self.cfg = store, llm, cfg
        self.publisher = publisher  # 返回 True 表示真的推送出去了（例如 Telegram 已配置）
        self.max_concurrent = int(cfg.get("max_concurrent", 2))
        self.max_attempts = int(cfg.get("step_attempts", 3))
        ap = cfg.get("approval") or {}
        self.min_conf = float(ap.get("min_confidence", 0.6))
        self.approve_prios = set(ap.get("require_for_priority") or ["P0"])
        self.human_timeout = float(ap.get("timeout_minutes", 10)) * 60
        self.undo_seconds = float(ap.get("undo_seconds", 5))
        self.recheck_delay = float(ap.get("recheck_delay_seconds", 60))
        at = cfg.get("auto_trigger") or {}
        self.auto_kinds = set(at.get("kinds") or [])
        self.auto_keywords = [k.lower() for k in at.get("keywords") or []]
        self.auto_per_hour = int(at.get("max_per_hour", 6))
        self._auto_times: deque[float] = deque()

        self.tasks: dict[str, Task] = {}
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.jobs: dict[str, asyncio.Task] = {}
        # 事件序号从启动时刻（毫秒）开始：服务重启后，浏览器带着旧的 Last-Event-ID 来，
        # 一定比新缓冲区里最早的序号小，于是收到 reset 重新拉快照，而不是以为「没有新事件」
        self.seq = int(time.time() * 1000)
        self.events: deque[tuple[int, str, str]] = deque(maxlen=4000)  # 断线补发用的环形缓冲
        self.clients: set[asyncio.Queue] = set()
        self._pending_delta: dict[tuple[str, str], list] = {}  # (task, step) -> [起始位置, 文本]
        self._undo: set[str] = set()
        self._load()

    # ---------------------------------------------------------------- 持久化
    def _load(self) -> None:
        for d in self.store.load_research_tasks(200):
            try:
                t = Task.from_dict(d)
            except Exception as e:  # 旧版本数据结构对不上时不要让服务起不来
                log.warning("skip unreadable research task: %s", e)
                continue
            if t.status in ("queued", "scheduled", "running"):
                # 服务重启：正在跑的任务没法接着跑（LLM 流已经断了），标记为中断，让人决定要不要重试
                idx = next((i for i, s in enumerate(t.steps) if s.status not in ("done", "skipped")), 0)
                s = t.steps[idx]
                s.status, s.retry_at = "failed", None
                err = StepError("interrupted", "服务重启，任务被中断", retryable=False, hint="点「重试」从这一步继续")
                s.error = err.to_dict()
                t.status, t.resume_from = "failed", idx
                t.error = {**err.to_dict(), "step": s.id, "skippable": s.id in SKIPPABLE}
                t.logs.append({"ts": time.time(), "step": s.id, "level": "error", "msg": "服务重启，任务被中断"})
                self._persist(t)
            self.tasks[t.id] = t

    def _persist(self, t: Task) -> None:
        self.store.save_research_task(t.id, t.created, t.status, json.dumps(t.to_dict(), ensure_ascii=False))

    # ---------------------------------------------------------------- 事件
    def _emit(self, etype: str, data: dict) -> None:
        self.seq += 1
        payload = json.dumps(data, ensure_ascii=False)
        ev = (self.seq, etype, payload)
        self.events.append(ev)
        for q in list(self.clients):
            if q.qsize() < 2000:
                q.put_nowait(ev)

    def _flush(self, task_id: str | None = None) -> None:
        for key in list(self._pending_delta):
            if task_id and key[0] != task_id:
                continue
            at, text = self._pending_delta.pop(key)
            self._emit("delta", {"task": key[0], "step": key[1], "at": at, "text": text})

    def _snapshot(self, t: Task) -> None:
        """任务的任何结构性变化都发一份完整快照。发之前先把攒着的流式文本发掉，保证顺序一致。"""
        self._flush(t.id)
        t.rev += 1
        t.updated = time.time()
        self._persist(t)
        self._emit("task", t.to_dict())

    def _delta(self, t: Task, step: Step, text: str) -> None:
        if not text:
            return
        key = (t.id, step.id)
        if key in self._pending_delta:
            self._pending_delta[key][1] += text
        else:
            self._pending_delta[key] = [len(step.text), text]
        step.text += text

    def _log(self, t: Task, step: str | None, msg: str, level: str = "info") -> None:
        t.logs.append({"ts": time.time(), "step": step, "level": level, "msg": msg, "round": t.rechecks})

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self.clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.clients.discard(q)

    def replay(self, after: int) -> list[tuple[int, str, str]] | None:
        """补发 after 之后的事件。缓冲区已经覆盖掉了就返回 None（浏览器需要重新拉快照）。"""
        if after >= self.seq:
            return []
        if not self.events or self.events[0][0] > after + 1:
            return None
        return [e for e in self.events if e[0] > after]

    def info(self) -> dict:
        day = time.time() - 86400
        used = [t.usage for t in self.tasks.values() if t.created > day]
        return {
            "mode": self.llm.mode,
            "model": getattr(self.llm, "model", ""),
            "max_concurrent": self.max_concurrent,
            "running": sum(1 for t in self.tasks.values() if t.status == "running"),
            "approval": {"min_confidence": self.min_conf, "require_for_priority": sorted(self.approve_prios),
                         "timeout_minutes": self.human_timeout / 60},
            "usage_24h": {"input": sum(u["input"] for u in used), "output": sum(u["output"] for u in used),
                          "cost": round(sum(u["cost"] for u in used), 4)},
            "telegram": bool(self.publisher and getattr(self.publisher, "enabled", True)),
        }

    def list(self) -> list[dict]:
        return [t.to_dict() for t in sorted(self.tasks.values(), key=lambda t: t.created, reverse=True)]

    # ---------------------------------------------------------------- 创建任务
    def maybe_auto(self, it: Item) -> None:
        """资讯流每来一条新消息都问一下：要不要自动研究？"""
        if not it.extra.get("fresh"):
            return
        reason = ""
        if it.extra.get("scenario"):
            from .demo import SCENARIOS

            reason = "演示场景「" + SCENARIOS[it.extra["scenario"]]["label"] + "」"
        elif it.kind in self.auto_kinds:
            reason = f"交易所公告（{it.source}）"
        else:
            low = it.text.lower()
            hit = next((k for k in self.auto_keywords if k in low), None)
            if hit:
                reason = f"命中关键词「{hit}」"
        if not reason:
            return
        now = time.time()
        while self._auto_times and now - self._auto_times[0] > 3600:
            self._auto_times.popleft()
        if len(self._auto_times) >= self.auto_per_hour and not it.extra.get("scenario"):
            log.info("research auto-trigger rate limited: %s", it.uid)
            return
        self._auto_times.append(now)
        d = it.to_dict()
        if it.extra.get("terms"):
            d["terms"] = it.extra["terms"]
        if it.extra.get("scenario"):
            d["scenario"] = it.extra["scenario"]
        self.create(d, "自动：" + reason)

    def find_by_item(self, uid: str) -> Task | None:
        return next((t for t in self.tasks.values() if t.item.get("uid") == uid and t.status != "cancelled"), None)

    def create(self, item: dict, reason: str) -> tuple[Task, bool]:
        existing = self.find_by_item(item["uid"])
        if existing:  # 同一条消息只研究一次
            return existing, False
        title = re.sub(r"\s+", " ", item.get("text", "")).strip()
        title = title[:60] + ("…" if len(title) > 60 else "")
        t = Task(id=uuid.uuid4().hex[:10], title=title, item=item, reason=reason, mode=self.llm.mode,
                 steps=[Step(id=i, agent=a, label=lbl) for i, a, lbl in STEP_DEFS])
        self._log(t, None, f"任务创建 · {reason}")
        self.tasks[t.id] = t
        self._snapshot(t)
        self.queue.put_nowait(t.id)
        return t, True

    # ---------------------------------------------------------------- 调度
    async def run(self) -> None:
        workers = [asyncio.create_task(self._worker()) for _ in range(self.max_concurrent)]
        await asyncio.gather(self._flush_loop(), self._tick_loop(), *workers)

    async def _flush_loop(self) -> None:
        while True:  # 流式文本攒 100ms 发一次，避免每个 token 一个事件
            await asyncio.sleep(0.1)
            self._flush()

    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            now = time.time()
            for t in list(self.tasks.values()):
                if t.status == "waiting_human" and t.human and t.human.get("deadline", now + 1) <= now:
                    # 超时：按安全默认处理 —— 不推送，只存档
                    self._log(t, "gate", "超时未处理，按安全默认：不推送，仅存档", "human")
                    self._resolve_human(t, "archive", by="超时默认")
                elif t.status == "scheduled" and t.not_before and t.not_before <= now:
                    t.status, t.not_before = "queued", None
                    self._snapshot(t)
                    self.queue.put_nowait(t.id)

    async def _worker(self) -> None:
        while True:
            tid = await self.queue.get()
            t = self.tasks.get(tid)
            if not t or t.status != "queued":
                continue
            job = asyncio.create_task(self._run(t))
            self.jobs[tid] = job
            # 用 wait 而不是 await job：任务被用户取消时，取消的是 job，不是 worker 本身
            await asyncio.wait([job])
            self.jobs.pop(tid, None)

    async def _run(self, t: Task) -> None:
        t.status = "running"
        t.started = t.started or time.time()
        t.error = None
        self._snapshot(t)
        try:
            for i in range(t.resume_from, len(t.steps)):
                step = t.steps[i]
                if step.status in ("done", "skipped"):
                    continue
                outcome = await self._run_step(t, step)
                if outcome != "ok":  # "park"（等人）或 "fail"
                    return
            t.status, t.finished = "done", time.time()
            self._log(t, None, "任务完成")
            self._snapshot(t)
        except asyncio.CancelledError:
            for s in t.steps:
                if s.status in ("running", "retrying"):
                    s.status, s.finished, s.retry_at = "cancelled", time.time(), None
            self._snapshot(t)
        except Exception as e:  # 兜底：程序 bug 不能让任务永远停在 running
            log.exception("research task %s crashed", t.id)
            t.status = "failed"
            t.error = {"code": "internal", "message": f"{type(e).__name__}: {e}", "retryable": False,
                       "hint": "程序内部错误，请看服务日志", "raw": "", "step": None, "skippable": False}
            self._snapshot(t)

    async def _run_step(self, t: Task, step: Step) -> str:
        step.status, step.started, step.finished = "running", time.time(), None
        step.attempts, step.error, step.text = 0, None, ""
        while True:
            step.attempts += 1
            step.retry_at = None
            if step.attempts > 1:
                step.text = ""
                self._log(t, step.id, f"第 {step.attempts} 次尝试", "retry")
            self._snapshot(t)
            try:
                await self.llm.before_step(t, step)  # 模拟模式在这里按剧本注入故障
                result = await getattr(self, "_exec_" + step.id)(t, step)
                if result == "park":
                    return "park"
                step.status, step.finished = "done", time.time()
                self._snapshot(t)
                return "ok"
            except StepError as e:
                self._log(t, step.id, f"{e.message}" + (f"（{e.raw[:120]}）" if e.raw else ""), "error")
                if e.retryable and step.attempts < self.max_attempts:
                    wait = e.retry_after or min(2 ** step.attempts, 30) * random.uniform(0.8, 1.2)
                    step.status, step.retry_at = "retrying", time.time() + wait
                    step.error = e.to_dict()
                    self._log(t, step.id, f"{wait:.0f} 秒后自动重试（{e.message}）", "retry")
                    self._snapshot(t)
                    await asyncio.sleep(wait)
                    step.status = "running"
                    continue
                step.status, step.finished, step.retry_at = "failed", time.time(), None
                step.error = e.to_dict()
                t.status = "failed"
                t.resume_from = STEP_INDEX[step.id]
                t.error = {**e.to_dict(), "step": step.id, "skippable": step.id in SKIPPABLE}
                self._log(t, step.id, f"{step.agent}失败，任务暂停，等待处理", "error")
                self._snapshot(t)
                return "fail"

    # ---------------------------------------------------------------- 各 agent
    async def _exec_collect(self, t: Task, step: Step) -> None:
        terms = extract_terms(t.item)
        self._log(t, step.id, "检索词：" + ("、".join(terms) if terms else "（没有抽到可用的检索词）"))
        self._snapshot(t)
        rows = self.store.search_related(terms, t.item.get("published", time.time()), 6 * 3600,
                                         exclude=t.item.get("uid", ""), limit=10)
        for r in rows:
            self._delta(t, step, f"· [{r['source']}] {r['text'][:80].strip()}\n")
            await asyncio.sleep(self.llm.collect_pause)
        sources = sorted({r["source"] for r in rows})
        step.output = {"terms": terms, "items": rows, "sources": sources}
        self._log(t, step.id, f"找到 {len(rows)} 条相关消息，来自 {len(sources)} 个来源")

    def _usage(self, t: Task, u: dict | None) -> None:
        if not u:
            return
        t.usage["input"] += u.get("input", 0)
        t.usage["output"] += u.get("output", 0)
        pin, pout = PRICES.get(getattr(self.llm, "model", ""), (0, 0))
        if self.llm.mode == "claude":
            t.usage["cost"] = round(t.usage["cost"] + (u.get("input", 0) * pin + u.get("output", 0) * pout) / 1e6, 5)

    def _related(self, t: Task) -> list[dict]:
        c = t.step("collect")
        return (c.output or {}).get("items", []) if c.status == "done" else []

    async def _exec_verify(self, t: Task, step: Step) -> None:
        out, usage = await self.llm.verify(t, self._related(t), lambda s: self._delta(t, step, s))
        self._usage(t, usage)
        out["confidence"] = max(0.0, min(1.0, float(out.get("confidence", 0))))
        step.output = out
        self._log(t, step.id, f"结论：{VERDICT_LABEL.get(out['verdict'], out['verdict'])} · 置信度 {out['confidence']:.0%}")

    async def _exec_assess(self, t: Task, step: Step) -> None:
        v = t.step("verify")
        verify = v.output if v.status == "done" else None
        out, usage = await self.llm.assess(t, self._related(t), verify, lambda s: self._delta(t, step, s))
        self._usage(t, usage)
        out["assets"] = [a.upper().lstrip("$") for a in out.get("assets", []) if a]
        step.output = out
        self._log(t, step.id, f"{out['direction']} · 影响{out['magnitude']} · {out['priority']}")

    async def _exec_write(self, t: Task, step: Step) -> None:
        v, a = t.step("verify"), t.step("assess")
        usage = await self.llm.write(t, self._related(t), v.output if v.status == "done" else None,
                                     a.output if a.status == "done" else None, lambda s: self._delta(t, step, s))
        self._usage(t, usage)
        step.output = {"brief": step.text.strip()}
        self._log(t, step.id, f"简报完成（{len(step.text.strip())} 字）")

    def _gate_question(self, t: Task) -> dict | None:
        """审批规则（不是 LLM）：返回要问人的问题，或 None 表示规则自己能决定。"""
        v, a = t.step("verify"), t.step("assess")
        verify = v.output if v.status == "done" else None
        prio = (a.output or {}).get("priority", "P1") if a.status == "done" else "P1"
        now = time.time()
        base = {"id": uuid.uuid4().hex[:8], "asked": now, "deadline": now + self.human_timeout,
                "default": "archive", "brief": t.step("write").output.get("brief", "") if t.step("write").output else ""}
        if verify is None or verify["verdict"] in ("conflicting", "unverified", "false") or verify["confidence"] < self.min_conf:
            if verify is None:
                why = "核查步骤被跳过，结论未经验证。"
            elif verify["verdict"] == "false":
                why = "核查员认为这条消息不实。"
            else:
                why = f"核查结论为「{VERDICT_LABEL[verify['verdict']]}」，置信度 {verify['confidence']:.0%}，低于 {self.min_conf:.0%}。"
            conflicts = (verify or {}).get("conflicts") or []
            return {**base, "kind": "low_confidence", "title": "证据不足，要推送吗？", "question": why,
                    "points": conflicts[:4],
                    "options": [
                        {"id": "archive", "label": "标为传闻，仅存档", "style": "primary", "hint": "不打扰，结论留在页面上"},
                        {"id": "recheck", "label": f"{int(self.recheck_delay)} 秒后重新核查", "style": "secondary",
                         "hint": "等更多消息出来再判断"},
                        {"id": "push", "label": "仍然推送", "style": "danger", "hint": "证据不足，风险自担"},
                    ]}
        if prio in self.approve_prios:
            return {**base, "kind": "high_priority", "title": "高优先级推送确认",
                    "question": f"分析师评为 {prio}（可能立刻影响价格）。推送前请确认简报内容，可以直接修改。",
                    "points": [], "editable": True,
                    "options": [
                        {"id": "push", "label": "确认推送", "style": "primary", "hint": f"{int(self.undo_seconds)} 秒内可撤销"},
                        {"id": "archive", "label": "不推送，存档", "style": "secondary", "hint": ""},
                    ]}
        return None

    async def _exec_gate(self, t: Task, step: Step) -> str | None:
        if step.output and step.output.get("decision"):  # 人已经回答过（从审批恢复）
            return None
        q = self._gate_question(t)
        if q:
            step.status = "waiting"
            t.human, t.status, t.resume_from = q, "waiting_human", STEP_INDEX["gate"]
            self._log(t, step.id, f"需要人工确认：{q['title']}", "human")
            self._snapshot(t)
            return "park"  # 停车：释放并发槽，等人回答后重新入队
        a = t.step("assess")
        prio = (a.output or {}).get("priority", "P1") if a.status == "done" else "P1"
        decision = "archive" if prio == "P2" else "push"
        why = "优先级 P2，不打扰，仅存档" if decision == "archive" else f"证据充分且优先级 {prio}，按规则自动推送"
        step.output = {"decision": decision, "by": "规则", "reason": why}
        self._log(t, step.id, why)
        return None

    async def _exec_publish(self, t: Task, step: Step) -> str | None:
        gate = t.step("gate").output or {}
        brief = gate.get("brief") or t.step("write").output.get("brief", "")
        if gate.get("decision") == "push" and gate.get("by") not in ("规则", None) and self.undo_seconds > 0:
            # 人点了推送：给 5 秒反悔时间
            deadline = time.time() + self.undo_seconds
            step.retry_at = deadline  # 前端用它画倒计时
            step.output = {"hold_until": deadline}
            self._log(t, step.id, f"{int(self.undo_seconds)} 秒后推送，可撤销")
            self._snapshot(t)
            while time.time() < deadline:
                if t.id in self._undo:
                    self._undo.discard(t.id)
                    step.status, step.retry_at, step.output = "pending", None, None
                    g = t.step("gate")
                    g.status, g.output = "waiting", None
                    t.human = {**(gate.get("question") or {}), "deadline": time.time() + self.human_timeout}
                    t.status, t.resume_from = "waiting_human", STEP_INDEX["gate"]
                    self._log(t, step.id, "已撤销推送，回到待确认", "human")
                    self._snapshot(t)
                    return "park"
                await asyncio.sleep(0.2)
            step.retry_at = None
        if gate.get("decision") == "push":
            sent = bool(self.publisher and self.publisher(self._format_push(t, brief)))
            channel = "Telegram【AI 分析】" if sent else "仅页面（Telegram 未配置，未实际发出）"
            t.result = {"outcome": "pushed", "channel": channel, "brief": brief, "by": gate.get("by")}
            self._log(t, step.id, f"已推送：{channel}")
        else:
            t.result = {"outcome": "archived", "channel": "页面", "brief": brief, "by": gate.get("by")}
            self._log(t, step.id, "已存档，未推送")
        step.output = {"outcome": t.result["outcome"], "channel": t.result["channel"]}
        return None

    def _format_push(self, t: Task, brief: str) -> str:
        import html
        v = t.step("verify").output or {}
        a = t.step("assess").output or {}
        head = f"🔬 <b>AI 研究员 · {html.escape(a.get('priority', ''))} · {html.escape(a.get('direction', ''))}</b>"
        conf = f"核查：{VERDICT_LABEL.get(v.get('verdict', ''), '未核实')} {v.get('confidence', 0):.0%}" if v else "核查：未核实"
        lines = [head, html.escape(brief), f"<i>{conf} · 来源 {html.escape(t.item.get('source', ''))}</i>"]
        if t.item.get("url"):
            lines.append(f'<a href="{html.escape(t.item["url"], quote=True)}">原文</a>')
        return "\n".join(lines)

    # ---------------------------------------------------------------- 人的动作
    def _resolve_human(self, t: Task, decision: str, by: str, brief: str | None = None) -> None:
        gate = t.step("gate")
        q = t.human or {}
        if decision == "recheck":
            self._log(t, "gate", f"{by}选择：{int(self.recheck_delay)} 秒后重新核查", "human")
            t.rechecks += 1
            for sid in ("collect", "verify", "assess", "write", "gate"):
                s = t.step(sid)
                s.status, s.output, s.text, s.error, s.attempts = "pending", None, "", None, 0
                s.started = s.finished = None
            t.human, t.status, t.resume_from = None, "scheduled", 0
            t.not_before = time.time() + self.recheck_delay
            self._log(t, None, f"第 {t.rechecks + 1} 轮：重新搜集、核查（之前的结论见上一轮记录）")
            self._snapshot(t)
            return
        final_brief = brief.strip() if brief and brief.strip() else q.get("brief", "")
        if brief and final_brief != q.get("brief", ""):
            self._log(t, "gate", f"{by}修改了简报", "human")
        gate.status, gate.finished = "done", time.time()
        gate.output = {"decision": decision, "by": by, "brief": final_brief, "question": q,
                       "reason": "人工确认推送" if decision == "push" else f"{by}：存档，不推送"}
        if by != "超时默认":
            self._log(t, "gate", f"{by}选择：{'推送' if decision == 'push' else '存档，不推送'}", "human")
        t.human, t.status, t.resume_from = None, "queued", STEP_INDEX["publish"]
        self._snapshot(t)
        self.queue.put_nowait(t.id)

    def act(self, tid: str, action: str, payload: dict) -> tuple[int, str]:
        """返回 (HTTP 状态码, 给人看的说明)。状态不允许这个动作时返回 409，前端据此提示「已经被处理了」。"""
        t = self.tasks.get(tid)
        if not t:
            return 404, "任务不存在"
        if action in ("push", "archive", "recheck"):
            if t.status != "waiting_human" or not t.human:
                return 409, f"这个任务已经不在等待确认了（当前：{STATUS_LABEL.get(t.status, t.status)}）"
            if payload.get("human_id") and payload["human_id"] != t.human.get("id"):
                return 409, "这个问题已经被回答过了"
            self._resolve_human(t, action, by="你", brief=payload.get("brief"))
            return 200, "ok"
        if action == "undo":
            pub = t.step("publish")
            if t.status != "running" or not (pub.output or {}).get("hold_until"):
                return 409, "已经推送出去了，无法撤销"
            self._undo.add(t.id)
            return 200, "ok"
        if action in ("retry", "skip"):
            if t.status != "failed":
                return 409, f"只有失败的任务可以{'重试' if action == 'retry' else '跳过'}"
            idx = t.resume_from
            s = t.steps[idx]
            if action == "skip":
                if s.id not in SKIPPABLE:
                    return 409, f"「{s.agent}」不能跳过"
                s.status, s.finished = "skipped", time.time()
                self._log(t, s.id, f"你跳过了{s.agent}，后续结论会标记为未经{s.label}", "human")
                t.resume_from = idx + 1
            else:
                s.status, s.error = "pending", None
                self._log(t, s.id, f"你要求重试{s.agent}", "human")
            t.status, t.error = "queued", None
            self._snapshot(t)
            self.queue.put_nowait(t.id)
            return 200, "ok"
        if action == "cancel":
            if t.status not in ACTIVE:
                return 409, "任务已经结束了"
            t.status, t.finished, t.human = "cancelled", time.time(), None
            for s in t.steps:
                if s.status == "waiting":
                    s.status = "cancelled"
            self._log(t, None, "你取消了任务", "human")
            job = self.jobs.get(t.id)
            if job:
                job.cancel()  # _run 里的 CancelledError 分支会把正在跑的步骤标成已取消并发快照
            else:
                self._snapshot(t)
            return 200, "ok"
        return 400, f"未知动作：{action}"


VERDICT_LABEL = {"confirmed": "已证实", "likely": "大概率属实", "unverified": "未核实", "conflicting": "证据冲突",
                 "false": "不实"}
STATUS_LABEL = {"queued": "排队中", "scheduled": "计划中", "running": "进行中", "waiting_human": "等待确认",
                "done": "已完成", "failed": "失败", "cancelled": "已取消"}
