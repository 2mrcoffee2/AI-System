import json

import httpx
import pytest
from pydantic import BaseModel

from agentos.router import (
    AgentOSError,
    ContextOverflow,
    ModelNotInstalled,
    OllamaTransportError,
    OllamaUnavailable,
    StructuredOutputError,
    ToolCall,
)
from tests.conftest import make_router


def ok_reply(content="привет", **extra):
    data = {
        "message": {"role": "assistant", "content": content},
        "done_reason": "stop",
        "prompt_eval_count": 20,
        "eval_count": 10,
        "eval_duration": 2_000_000_000,
        "prompt_eval_duration": 1_000_000_000,
        "load_duration": 3_000_000_000,
        "total_duration": 6_000_000_000,
    }
    data.update(extra)
    return httpx.Response(200, json=data)


def test_chat_sends_role_settings(cfg):
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return ok_reply()

    r = make_router(cfg, handler)
    res = r.chat("heavy", [{"role": "user", "content": "hi"}])
    assert seen["model"] == "m-heavy"
    assert seen["options"]["num_ctx"] == 1000
    assert seen["think"] is True              # из роли
    assert seen["stream"] is False
    assert res.content == "привет"
    assert res.tokens_per_s == pytest.approx(5.0)
    assert res.load_s == pytest.approx(3.0)


def test_think_override_and_omitted(cfg):
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return ok_reply()

    r = make_router(cfg, handler)
    r.chat("fast", [{"role": "user", "content": "x"}])
    r.chat("heavy", [{"role": "user", "content": "x"}], think=False)
    assert "think" not in bodies[0]           # у роли fast think не задан
    assert bodies[1]["think"] is False        # явный аргумент важнее роли


def test_unknown_role(cfg):
    r = make_router(cfg, lambda req: ok_reply())
    with pytest.raises(AgentOSError, match="Неизвестная роль"):
        r.chat("nope", [])


class Answer(BaseModel):
    verdict: str
    score: int


def test_structured_ok_and_schema_sent(cfg):
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return ok_reply('{"verdict": "ok", "score": 5}')

    res = make_router(cfg, handler).chat("fast", [{"role": "user", "content": "q"}], schema=Answer)
    assert res.parsed == Answer(verdict="ok", score=5)
    assert seen["format"]["properties"]["score"]["type"] == "integer"


def test_structured_retries_then_succeeds(cfg):
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        return ok_reply("не json" if len(calls) == 1 else '{"verdict": "ok", "score": 1}')

    res = make_router(cfg, handler).chat("fast", [{"role": "user", "content": "q"}], schema=Answer)
    assert res.parsed.score == 1
    assert len(calls) == 2
    # вторая попытка содержит неудачный ответ и просьбу исправить
    assert calls[1]["messages"][-2]["content"] == "не json"
    assert "схеме" in calls[1]["messages"][-1]["content"]


def test_structured_gives_up(cfg):
    r = make_router(cfg, lambda req: ok_reply("мусор"))
    with pytest.raises(StructuredOutputError):
        r.chat("fast", [{"role": "user", "content": "q"}], schema=Answer, max_retries=1)


def test_transport_interruption_is_distinct_from_structured_output_error(cfg):
    def handler(req):
        raise httpx.RemoteProtocolError("connection closed", request=req)

    with pytest.raises(OllamaTransportError, match="RemoteProtocolError"):
        make_router(cfg, handler).chat("fast", [{"role": "user", "content": "q"}], schema=Answer)


def test_prompt_too_big_is_rejected_before_sending(cfg):
    sent = []

    def handler(req):
        sent.append(1)
        return ok_reply()

    r = make_router(cfg, handler)
    with pytest.raises(ContextOverflow):
        r.chat("fast", [{"role": "user", "content": "я" * 5000}])   # ≈1667 ток > окна 1000
    assert sent == []


def test_server_side_truncation_detected(cfg):
    r = make_router(cfg, lambda req: ok_reply(prompt_eval_count=1000))
    with pytest.raises(ContextOverflow, match="обрезан"):
        r.chat("fast", [{"role": "user", "content": "привет"}])


def test_generation_cut_by_window(cfg):
    r = make_router(cfg, lambda req: ok_reply(done_reason="length"))
    with pytest.raises(ContextOverflow, match="неполный"):
        r.chat("fast", [{"role": "user", "content": "привет"}])


def test_ollama_down(cfg):
    def handler(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(OllamaUnavailable, match="mirrored"):
        make_router(cfg, handler).ping()


def test_model_missing(cfg):
    r = make_router(cfg, lambda req: httpx.Response(404, json={"error": "model not found"}))
    with pytest.raises(ModelNotInstalled):
        r.chat("fast", [{"role": "user", "content": "x"}])


def test_server_error_message_passed_through(cfg):
    r = make_router(cfg, lambda req: httpx.Response(500, text="llama-server reported out-of-memory"))
    with pytest.raises(AgentOSError, match="out-of-memory"):
        r.chat("fast", [{"role": "user", "content": "x"}])


def test_check_roles_and_latest_tag(cfg):
    def handler(req):
        return httpx.Response(200, json={"models": [{"name": "m-fast"}, {"name": "m-embed:latest"}]})

    rows = make_router(cfg, handler).check_roles()
    assert rows == [("fast", "m-fast", True), ("heavy", "m-heavy", False), ("embed", "m-embed", True)]


def test_embed(cfg):
    def handler(req):
        assert req.url.path == "/api/embed"
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2], [0.3, 0.4]]})

    assert make_router(cfg, handler).embed(["a", "b"]) == [[0.1, 0.2], [0.3, 0.4]]


@pytest.mark.parametrize("message", [
    {"tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}]},
    {"tool_calls": [{"function": {"name": "read_file", "arguments": '{"path":"a.py"}'}}]},
    {"content": '<tool_call>{"name":"read_file","arguments":{"path":"a.py"}}</tool_call>'},
    {"content": '```json\n{"name":"read_file","arguments":{"path":"a.py"}}\n```'},
])
def test_known_tool_call_formats(cfg, message):
    specs = [{"function": {"name": "read_file", "parameters": {"type": "object"}}}]

    def handler(req):
        assert json.loads(req.content)["tools"] == specs
        return ok_reply(message=message)

    result = make_router(cfg, handler).chat("fast", [], tools=specs)
    assert result.tool_calls == [ToolCall("read_file", {"path": "a.py"})]


def test_unknown_text_tool_is_ignored(cfg):
    message = {"content": '<tool_call>{"name":"host_exec","arguments":{}}</tool_call>'}
    specs = [{"function": {"name": "read_file"}}]
    result = make_router(cfg, lambda req: ok_reply(message=message)).chat("fast", [], tools=specs)
    assert result.tool_calls == []


def test_tool_schema_counts_toward_context(cfg):
    specs = [{"function": {"name": "read_file", "description": "x" * 4000}}]
    sent = []

    def handler(req):
        sent.append(req)
        return ok_reply()

    with pytest.raises(ContextOverflow):
        make_router(cfg, handler).chat("fast", [], tools=specs)
    assert sent == []


def test_unload_sends_keep_alive_zero(cfg):
    def handler(req):
        body = json.loads(req.content)
        assert req.url.path == "/api/generate"
        assert body["model"] == "m-heavy" and body["keep_alive"] == 0
        return httpx.Response(200, json={"done": True})

    make_router(cfg, handler).unload("m-heavy")
