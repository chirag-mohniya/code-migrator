"""The Claude adapter against a local stand-in for the API. No key and no network are used."""

import json

import anthropic
import httpx2
import pytest

from core.contracts import MigrationError, ModelRequest
from providers.claude import Claude

REQUEST = ModelRequest("plan", "system text", "shared text", "the prompt", {"type": "object"}, 5000)


def events(text, stop):
    usage = {
        "input_tokens": 100,
        "output_tokens": 1,
        "cache_read_input_tokens": 1000,
        "cache_creation_input_tokens": 200,
    }
    message = {
        "id": "m",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    items = [{"type": "message_start", "message": message}]
    if text:
        items += [
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 0},
        ]
    items += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 50},
        },
        {"type": "message_stop"},
    ]
    return "".join(f"event: {i['type']}\ndata: {json.dumps(i)}\n\n" for i in items)


def claude(text="", stop="end_turn", status=200, sent=None, message="no"):
    def handle(request):
        if sent is not None:
            sent.append(json.loads(request.content))
        if status != 200:
            return httpx2.Response(status, json={"type": "error", "error": {"type": "x", "message": message}})
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=events(text, stop))

    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle))
    return Claude(client=anthropic.Anthropic(api_key="test", http_client=http, max_retries=0))


def test_a_good_answer_is_read_and_priced():
    sent = []
    ai = claude('{"a": 1}', sent=sent)
    result = ai.generate(REQUEST)
    assert result.data == {"a": 1}
    # 100 x $4 + 50 x $20 + 1000 x $0.20 + 200 x $5, per million
    assert result.usage.cost(ai.price) == pytest.approx(0.0026)
    [body] = sent
    assert body["model"] == "claude-opus-5-6" and body["stream"] is True and body["max_tokens"] == 5000
    assert body["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": {"type": "object"}},
    }
    assert "thinking" not in body and "temperature" not in body and "tools" not in body
    parts = body["messages"][0]["content"]
    assert [p["text"] for p in parts] == ["shared text", "the prompt"]
    assert "cache_control" in parts[0] and "cache_control" not in parts[1]


@pytest.mark.parametrize(
    ("text", "stop", "problem"),
    [
        ('{"a": 1}', "max_tokens", "cut off"),
        ('{"a": 1}', "refusal", "declined"),
        ("", "schema_enforcement_failed", "shape"),
        ('{"a": ', "end_turn", "valid JSON"),
    ],
)
def test_an_unusable_answer_is_never_returned_but_still_costs(text, stop, problem):
    result = claude(text, stop).generate(REQUEST)
    assert result.data is None and problem in result.problem
    assert result.usage.output == 50


def test_the_key_and_model_are_checked_before_any_work():
    with pytest.raises(MigrationError, match="did not accept"):
        claude(status=401).verify()
    with pytest.raises(MigrationError, match="can't use claude-opus-5-6"):
        claude(status=404).verify()


def test_a_missing_key_gives_a_clear_message(monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(MigrationError, match="No Anthropic sign-in"):
        Claude().verify()


def test_a_rejected_key_gives_a_clear_message():
    with pytest.raises(MigrationError, match="did not accept"):
        claude(status=401).generate(REQUEST)


def test_a_model_without_a_price_is_refused():
    with pytest.raises(MigrationError, match="No price"):
        Claude("some-model")


def test_no_credit_is_found_before_any_code_is_sent():
    with pytest.raises(MigrationError, match="no credit left"):
        claude(status=400, message="Your credit balance is too low to access the API").verify()


def test_a_dropped_connection_is_tried_again(monkeypatch):
    monkeypatch.setattr("providers.claude.CONNECTION_WAIT", 0)
    calls = []

    def handle(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx2.ConnectError("dropped")
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, text=events('{"a": 1}', "end_turn")
        )

    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle))
    ai = Claude(client=anthropic.Anthropic(api_key="test", http_client=http, max_retries=0))
    assert ai.generate(REQUEST).data == {"a": 1} and len(calls) == 3
