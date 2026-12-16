"""LLM adapter. Structured output only (forced tool call), cost metered, budget capped.

Model output is DATA until a deterministic validator says otherwise. Nothing here returns free text
that downstream code could mistake for an instruction.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Protocol

from engine.config import get_settings
from engine.core import clock, cost
from engine.db.session import session_scope

log = logging.getLogger("tidemark.llm")


class LLMUnavailable(RuntimeError):
    pass


class LLMBudgetExceeded(RuntimeError):
    pass


class LLM(Protocol):
    def structured(self, *, system: str, user: str, schema: dict, tool_name: str, model: str, kind: str,
                   run_id: int | None = None, max_tokens: int = 1200) -> dict: ...


class _Guard:
    """Daily USD budget + calls-per-minute ceiling: a misfiring scheduler cannot loop the model."""

    def __init__(self, per_minute: int = 60):
        self.per_minute, self.calls, self.lock = per_minute, [], threading.Lock()

    def check(self) -> None:
        with self.lock:
            t = time.monotonic()
            self.calls = [c for c in self.calls if t - c < 60]
            if len(self.calls) >= self.per_minute:
                raise LLMBudgetExceeded(f"more than {self.per_minute} LLM calls in a minute; refusing (loop guard)")
            self.calls.append(t)
        with session_scope() as s:
            spent = cost.llm_spend_today(s)
        if spent >= get_settings().llm_daily_budget_usd:
            raise LLMBudgetExceeded(f"daily LLM budget ${get_settings().llm_daily_budget_usd:.2f} reached (spent ${spent:.2f})")


class AnthropicLLM:
    def __init__(self, api_key: str | None = None):
        import anthropic

        self.client = anthropic.Anthropic(api_key=api_key or get_settings().anthropic_api_key, max_retries=2, timeout=60)
        self.guard = _Guard()

    def structured(self, *, system: str, user: str, schema: dict, tool_name: str, model: str, kind: str,
                   run_id: int | None = None, max_tokens: int = 1200) -> dict:
        self.guard.check()
        resp = self.client.messages.create(
            model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}],
            tools=[{"name": tool_name, "description": "Return the structured result.", "input_schema": schema}],
            tool_choice={"type": "tool", "name": tool_name},
        )
        with session_scope() as s:
            cost.record_cost(s, run_id=run_id, provider="anthropic", model=model, input_tokens=resp.usage.input_tokens,
                             output_tokens=resp.usage.output_tokens, kind=kind)
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use":
                return dict(block.input)
        raise ValueError("model returned no structured output")


def _gemini_schema(node: Any) -> Any:
    """Gemini accepts an OpenAPI-style subset of JSON Schema: drop keys it rejects, keep the rest."""
    drop = {"additionalProperties", "$schema", "title", "default", "examples"}
    if isinstance(node, dict):
        return {k: _gemini_schema(v) for k, v in node.items() if k not in drop}
    if isinstance(node, list):
        return [_gemini_schema(v) for v in node]
    return node


class GeminiLLM:
    """Google Gemini over REST (httpx; no extra SDK). JSON-schema-constrained output, cost metered like the Anthropic path."""

    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(self, api_key: str | None = None, transport: Any = None):
        import httpx

        self.key = api_key or get_settings().gemini_api_key
        self.http = httpx.Client(timeout=60, transport=transport)
        self.guard = _Guard()

    def structured(self, *, system: str, user: str, schema: dict, tool_name: str, model: str, kind: str,
                   run_id: int | None = None, max_tokens: int = 1200) -> dict:
        import json

        self.guard.check()
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": _gemini_schema(schema),
                                 "maxOutputTokens": max(max_tokens, 4096)},  # temperature left at the model default
        }
        schema_dropped = False
        last: Exception | None = None
        data: dict = {}
        for attempt in range(3):
            try:
                r = self.http.post(self.URL.format(model=model), json=body, headers={"x-goog-api-key": self.key})
                if r.status_code in (429, 500, 502, 503, 504):
                    raise LLMUnavailable(f"gemini HTTP {r.status_code}")
                if r.status_code == 400 and not schema_dropped and "schema" in r.text.lower():
                    # The schema dialect was rejected: fall back to plain JSON mode with the schema stated in the prompt.
                    # Python validators downstream are the real gate either way.
                    schema_dropped = True
                    body["generationConfig"].pop("responseSchema", None)
                    body["systemInstruction"] = {"parts": [{"text": system + "\n\nReturn ONLY a JSON object matching this JSON Schema:\n" + json.dumps(schema)}]}
                    log.warning("gemini rejected responseSchema; retrying in plain JSON mode")
                    continue
                if r.status_code >= 400:
                    raise ValueError(f"gemini HTTP {r.status_code}: {r.text[:200]}")
                data = r.json()
                last = None
                break
            except LLMUnavailable as e:
                last = e
                time.sleep(1.5 * (attempt + 1))
        if last is not None:
            raise last
        u = data.get("usageMetadata", {})
        with session_scope() as s:
            cost.record_cost(s, run_id=run_id, provider="gemini", model=model, input_tokens=int(u.get("promptTokenCount", 0)),
                             output_tokens=int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0)), kind=kind)
        cands = data.get("candidates") or []
        if not cands:
            raise ValueError(f"model returned no candidates (promptFeedback={data.get('promptFeedback')})")
        text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
        try:
            out = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"model returned invalid JSON (finishReason={cands[0].get('finishReason')})") from e
        if not isinstance(out, dict):
            raise ValueError("model returned non-object JSON")
        return out


class FakeLLM:
    """Scriptable stand-in for tests and offline dry runs. handlers: kind or tool_name -> fn(system, user) -> dict."""

    def __init__(self, handlers: dict[str, Callable[[str, str], dict]] | None = None, record_costs: bool = False):
        self.handlers = handlers or {}
        self.calls: list[dict[str, Any]] = []
        self.record_costs = record_costs

    def structured(self, *, system: str, user: str, schema: dict, tool_name: str, model: str, kind: str,
                   run_id: int | None = None, max_tokens: int = 1200) -> dict:
        self.calls.append({"system": system, "user": user, "tool": tool_name, "model": model, "kind": kind})
        fn = self.handlers.get(tool_name) or self.handlers.get(kind)
        if fn is None:
            raise LLMUnavailable(f"no fake handler for {tool_name}/{kind}")
        if self.record_costs:
            with session_scope() as s:
                cost.record_cost(s, run_id=run_id, provider="fake", model=model, input_tokens=len(system + user) // 4,
                                 output_tokens=120, kind=kind)
        return fn(system, user)


class UnavailableLLM:
    def structured(self, **kw) -> dict:
        raise LLMUnavailable("no LLM key set (GEMINI_API_KEY or ANTHROPIC_API_KEY)")


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        st = get_settings()
        if not st.llm_configured:
            _llm = UnavailableLLM()
        else:
            _llm = GeminiLLM() if st.provider == "gemini" else AnthropicLLM()
    return _llm


def set_llm(llm: LLM | None) -> None:
    global _llm
    _llm = llm
