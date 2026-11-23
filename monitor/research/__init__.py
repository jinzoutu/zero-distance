"""AI 研究员。入口：build_engine()。设计说明见 docs/ai-researcher-design.md。"""
from __future__ import annotations

import logging
import os
from typing import Callable

from ..store import Store
from .agents import ClaudeLLM, MockLLM
from .engine import ResearchEngine

log = logging.getLogger(__name__)


def build_engine(cfg: dict, store: Store, publisher: Callable[[str], bool] | None) -> ResearchEngine | None:
    rc = cfg.get("research") or {}
    if not rc.get("enabled", True):
        return None
    mode = (os.environ.get("RESEARCH_MODE") or rc.get("mode", "auto")).lower()
    has_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if mode == "claude" and not has_key:
        log.warning("research.mode=claude 但没有 ANTHROPIC_API_KEY，改用模拟模式")
        mode = "mock"
    if mode == "auto":
        mode = "claude" if has_key else "mock"
    if mode == "claude":
        model = os.environ.get("CLAUDE_MODEL") or rc.get("model", "claude-opus-5-5")
        llm = ClaudeLLM(model, rc.get("effort", "low"))
    else:
        llm = MockLLM()
        llm.store = store
    log.info("AI 研究员：%s", f"Claude ({llm.model})" if mode == "claude" else "模拟回放模式（没有 ANTHROPIC_API_KEY）")
    return ResearchEngine(store, llm, rc, publisher)
