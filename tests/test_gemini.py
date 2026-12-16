from __future__ import annotations

import json

import httpx
import pytest

from engine.adapters.llm import GeminiLLM, LLMUnavailable, _gemini_schema
from engine.config import get_settings, reset_settings_cache
from engine.db.models import CostEvent
from engine.db.session import session_scope

SCHEMA = {"type": "object", "additionalProperties": False, "properties": {"x": {"type": "integer", "minimum": 0}}, "required": ["x"]}


def _llm(handler):
    return GeminiLLM(api_key="k", transport=httpx.MockTransport(handler))


def test_structured_parses_json_and_meters_cost():
    seen = {}

    def h(req: httpx.Request):
        seen["key"] = req.headers["x-goog-api-key"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"x": 3}'}]}}],
                                         "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 50, "thoughtsTokenCount": 10}})

    out = _llm(h).structured(system="s", user="u", schema=SCHEMA, tool_name="t", model="gemini-2.5-flash", kind="analyst")
    assert out == {"x": 3}
    assert seen["key"] == "k" and "additionalProperties" not in json.dumps(seen["body"]["generationConfig"]["responseSchema"])
    with session_scope() as s:
        ev = s.query(CostEvent).one()
        assert ev.provider == "gemini" and ev.input_tokens == 1000 and ev.output_tokens == 60 and ev.usd > 0


def test_invalid_json_and_blocked_prompt_raise():
    bad = lambda r: httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}, "finishReason": "MAX_TOKENS"}], "usageMetadata": {}})
    with pytest.raises(ValueError):
        _llm(bad).structured(system="s", user="u", schema=SCHEMA, tool_name="t", model="m", kind="k")
    blocked = lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})
    with pytest.raises(ValueError):
        _llm(blocked).structured(system="s", user="u", schema=SCHEMA, tool_name="t", model="m", kind="k")


def test_http_errors(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(LLMUnavailable):
        _llm(lambda r: httpx.Response(503)).structured(system="s", user="u", schema=SCHEMA, tool_name="t", model="m", kind="k")
    with pytest.raises(ValueError):  # a 4xx is not retried
        _llm(lambda r: httpx.Response(400, text="bad key")).structured(system="s", user="u", schema=SCHEMA, tool_name="t", model="m", kind="k")


def test_schema_rejection_falls_back_to_json_mode():
    calls = []

    def h(req: httpx.Request):
        body = json.loads(req.content)
        calls.append(body)
        if "responseSchema" in body["generationConfig"]:
            return httpx.Response(400, text="Invalid JSON payload: unknown field responseSchema")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"x": 1}'}]}}], "usageMetadata": {}})

    out = _llm(h).structured(system="sys", user="u", schema=SCHEMA, tool_name="t", model="m", kind="k")
    assert out == {"x": 1} and len(calls) == 2
    assert "JSON Schema" in calls[1]["systemInstruction"]["parts"][0]["text"] and "temperature" not in calls[1]["generationConfig"]


def test_schema_sanitiser_keeps_constraints():
    assert _gemini_schema(SCHEMA) == {"type": "object", "properties": {"x": {"type": "integer", "minimum": 0}}, "required": ["x"]}


def test_provider_selection_and_model_swap(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    reset_settings_cache()
    st = get_settings()
    assert st.provider == "gemini" and st.llm_configured
    assert st.model_analyst.startswith("gemini") and st.model_classifier.startswith("gemini")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    reset_settings_cache()
    assert get_settings().provider == "anthropic" and get_settings().model_analyst.startswith("claude")
    reset_settings_cache()
