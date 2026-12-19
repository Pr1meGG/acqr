"""Check optional service failures through the real analysis endpoint."""

import asyncio
import json
import sys
from types import ModuleType, SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from main import app
from services import ai_explainer as ai
from services import analyzer

client = TestClient(app)


def analyze(code):
    response = client.post("/analyze", json={"code": code})
    assert response.status_code == 200
    return response.json()["errors"]


@pytest.mark.parametrize("report", ["", "not json", "{}", "[null]", '[{"line":1}]'])
def test_unavailable_linter(monkeypatch, report):
    monkeypatch.setattr(analyzer, "run_pylint", lambda code: report)
    issues = analyze("def f(x): return x + Left + Right")
    assert {i["error"] for i in issues} == {
        "Undefined variable 'Left'", "Undefined variable 'Right'"
    }
    assert all(i["fix"] is None and i["suggestion"] for i in issues)
    assert analyze('print("=== (")') == []


def test_real_linter_or_fallback_preserves_names():
    issues = analyze("print(MissingA, MissingB)")
    assert len(issues) == 2
    for name in ("MissingA", "MissingB"):
        assert any(name in i["explanation"] and i["fix"] is None for i in issues)


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(analyzer, "run_pylint", lambda code: "")
    monkeypatch.setattr(ai, "_AI_CACHE", {})
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    google = ModuleType("google")
    sdk = ModuleType("google.generativeai")
    google.generativeai = sdk
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.generativeai", sdk)
    sdk.configure = lambda **kwargs: None
    sdk.GenerativeModel = lambda name: sdk
    sdk.calls = 0

    async def generate(*args, **kwargs):
        sdk.calls += 1
        assert kwargs["request_options"]["timeout"] == ai.AI_TIMEOUT_SECONDS
        if sdk.reply == "stall":
            await asyncio.sleep(5)
        if sdk.reply == "error":
            raise RuntimeError("sensitive details")
        return SimpleNamespace(text=sdk.reply)

    sdk.generate_content_async = generate
    return sdk


@pytest.mark.parametrize("reply", [
    "error", "stall", "invalid", "[]", '{"issues":[{"line":[]}] }',
    '{"issues":[{"line":2,"message":"bad","type":"lint"}]}',
    '{"issues":[{"line":1,"message":"bad","type":"lint","confidence":NaN}]}',
    '{"issues":[],"fix":{"type":"patch","changes":[null]}}',
])
def test_provider_failure_preserves_static_output(monkeypatch, provider, reply, caplog):
    code = "print(Unknown)"
    monkeypatch.setenv("GEMINI_API_KEY", "")
    expected = analyze(code)
    assert expected and provider.calls == 0
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(ai, "AI_TIMEOUT_SECONDS", 0.02)
    provider.reply = reply
    assert analyze(code) == expected
    assert provider.calls == 1 and not ai._AI_CACHE
    assert "sensitive details" not in caplog.text


def test_model_setup_failure(provider):
    def fail(**kwargs):
        raise ValueError("bad config")

    provider.configure = fail
    assert analyze("print(Missing)")[0]["source"] == ["static"]


def test_valid_review_cache_and_key_removal(monkeypatch, provider):
    provider.reply = json.dumps({
        "issues": [{"line": 1, "message": "Example", "type": "logical"}],
        "explanation": "An example review.",
    })
    code = "print(1)"
    assert analyze(code)[0]["source"] == ["ai"]
    assert analyze(code)[0]["error"] == "Example"
    assert provider.calls == 1
    monkeypatch.setenv("GEMINI_API_KEY", " ")
    assert analyze(code) == []


@pytest.mark.parametrize("code", [
    'print("while True: / 0")', "print(10 / 0.5)", "print(1 / 2)  # /0",
    "while True:\n    if input(): break", 'print("%s" % 0)',
    "while True and False: pass",
])
def test_no_fake_runtime_warnings(monkeypatch, code):
    monkeypatch.setattr(analyzer, "run_pylint", lambda code: "")
    assert not [i for i in analyze(code) if i["type"] == "runtime"]


@pytest.mark.parametrize("code", [
    "print(1 / (-0.0))", "print(4 // 0)", "print(5 % 0)",
    "while True:\n    for i in range(2): break",
])
def test_no_guessing_replacement_or_loop_exit(code):
    (issue,) = analyzer.detect_runtime_risks(code)
    assert issue["fix"] is None


def test_definite_error_survives_other_warnings_and_ai(provider):
    provider.reply = json.dumps({
        "issues": [{"line": 1, "message": "Possible risk", "type": "runtime"}],
    })
    issues = analyze("print(1/0, 2/y)")
    assert any(i["error"] == "Division by zero" and i["severity"] == "high" for i in issues)


def test_unreachable_break():
    (issue,) = analyzer.detect_runtime_risks("while True:\n    if False: break")
    assert issue["message"] == "Possible infinite loop"


def test_cache_eviction(monkeypatch, provider):
    monkeypatch.setattr(ai, "CACHE_LIMIT", 1)
    provider.reply = '{"issues":[]}'
    for code in ("print(1)", "print(2)", "print(1)"):
        assert analyze(code) == []
    assert len(ai._AI_CACHE) == 1 and provider.calls == 3
