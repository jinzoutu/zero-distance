"""AI scoring via the xAI chat completions API (OpenAI-compatible, no extra SDK)."""
from __future__ import annotations

import asyncio
import json
import logging
import os

import httpx

from .analysis_common import SCHEMA, SYSTEM, build_user_message, parse_results
from .models import Item

log = logging.getLogger(__name__)

# Cheap, fast, and documented to support structured outputs.
# https://docs.x.ai/developers/models/grok-4.20-non-reasoning
DEFAULT_MODEL = "grok-4.20-0309-non-reasoning"
_DEFAULT_BASE = "https://api.x.ai/v1"


class XaiAnalyzer:
    provider = "xai"

    def __init__(self, model: str | None = None, *, api_key: str | None = None,
                 base_url: str | None = None, client: httpx.AsyncClient | None = None):
        configured = (model or "").strip()
        from_env = (os.environ.get("XAI_MODEL") or "").strip()
        self.model = configured or from_env or DEFAULT_MODEL
        self.api_key = api_key if api_key is not None else os.environ.get("XAI_API_KEY", "")
        raw_base = base_url if base_url is not None else os.environ.get("XAI_BASE_URL")
        self.base_url = (raw_base or _DEFAULT_BASE).strip().rstrip("/")
        self._client = client
        self._owns_client = False
        self._use_schema = True
        self.retry_delays = (0.5, 1.0)  # two retries after 429 / 5xx

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
            self._owns_client = True
        return self._client

    def _payload(self, user: str, use_schema: bool) -> dict:
        if use_schema:
            system = SYSTEM
            response_format = {
                "type": "json_schema",
                "json_schema": {"name": "results", "schema": SCHEMA, "strict": True},
            }
        else:
            system = (
                SYSTEM
                + "\n\n只输出一个 JSON 对象，不要 markdown 或额外说明。必须严格符合以下 JSON Schema：\n"
                + json.dumps(SCHEMA, ensure_ascii=False)
            )
            response_format = {"type": "json_object"}
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": response_format,
        }

    async def _complete(self, user: str) -> dict | None:
        """POST one batch. None means the batch should be recorded as all-missing."""
        client = await self._ensure_client()
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        use_schema = self._use_schema
        retries_left = len(self.retry_delays)
        while True:
            try:
                resp = await client.post(url, headers=headers, json=self._payload(user, use_schema), timeout=30.0)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if retries_left == 0:
                    log.warning("xAI request failed: %s", e)
                    return None
                delay = self.retry_delays[min(len(self.retry_delays) - retries_left, len(self.retry_delays) - 1)]
                retries_left -= 1
                log.warning("xAI request error (%s), retrying", type(e).__name__)
                await asyncio.sleep(delay)
                continue
            if resp.status_code == 401:
                log.error("XAI_API_KEY 无效")
                return None
            if resp.status_code in (400, 422) and use_schema:
                log.warning("model %s rejected json_schema (%s); falling back to json_object", self.model, resp.status_code)
                use_schema = False
                self._use_schema = False
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if retries_left == 0:
                    log.warning("xAI HTTP %s after retries", resp.status_code)
                    return None
                delay = self.retry_delays[min(len(self.retry_delays) - retries_left, len(self.retry_delays) - 1)]
                retries_left -= 1
                log.warning("xAI HTTP %s, retrying in %.1fs", resp.status_code, delay)
                await asyncio.sleep(delay)
                continue
            if resp.status_code >= 400:
                log.warning("xAI HTTP %s: %s", resp.status_code, resp.text[:300])
                return None
            try:
                return resp.json()
            except json.JSONDecodeError:
                log.warning("xAI returned a non-JSON body")
                return None

    async def analyze(self, items: list[Item], recent_headlines: list[str]) -> list[dict | None]:
        """Returns one result dict per item (None if the model gave nothing for that item)."""
        if not items:
            return []
        user = build_user_message(items, recent_headlines)
        data = await self._complete(user)
        if data is None:
            return [None] * len(items)
        usage = data.get("usage") or {}
        prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
        completion = usage.get("completion_tokens", usage.get("output_tokens"))
        log.info("analyzed %d items (in=%s out=%s tokens)", len(items), prompt, completion)
        text = _message_text(data)
        parsed = parse_results(text, len(items))
        if parsed is None:
            log.warning("could not parse model output: %r", text[:300])
            return [None] * len(items)
        return parsed


def _message_text(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(str(part.get("text") or ""))
        return "".join(parts)
    return ""
