"""AI scoring of incoming items with Claude (structured JSON output, batched for cost + latency)."""
from __future__ import annotations

import logging

import anthropic

from .analysis_common import SCHEMA, SYSTEM, build_user_message, parse_results
from .models import Item

log = logging.getLogger(__name__)

# Models that support server-side refusal fallbacks (fallbacks="default").
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-2", "claude-fable-5-1", "claude-sonnet-5-5"}


class Analyzer:
    provider = "claude"

    def __init__(self, model: str, effort: str = "low"):
        self.client = anthropic.AsyncAnthropic()
        self.model = model
        self.effort = effort

    async def analyze(self, items: list[Item], recent_headlines: list[str]) -> list[dict | None]:
        """Returns one result dict per item (None if the model gave nothing for that item)."""
        user = build_user_message(items, recent_headlines)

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
        parsed = parse_results(text, len(items))
        if parsed is None:
            log.warning("could not parse model output: %r", text[:300])
            return [None] * len(items)
        u = resp.usage
        log.info("analyzed %d items (in=%s out=%s tokens)", len(items), u.input_tokens, u.output_tokens)
        return parsed
