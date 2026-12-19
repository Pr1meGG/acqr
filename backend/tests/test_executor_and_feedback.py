"""Executor (subprocess) and feedback-store behaviour.

The executor tests run trivial snippets only; they are not a sandbox
test — there is no sandbox (see services/executor.py docstring).
"""

import asyncio

import pytest
from fastapi import WebSocketDisconnect

from services import feedback_engine
from services.executor import run_python_interactive


class FakeWebSocket:
    """Collects send_text calls; receive_text acts like a disconnect."""

    def __init__(self):
        self.sent = []
        self.closed = False

    async def send_text(self, text):
        self.sent.append(text)

    async def receive_text(self):
        raise WebSocketDisconnect(code=1000)

    async def close(self):
        self.closed = True


def test_interactive_executor_streams_stdout_and_exit_marker():
    ws = FakeWebSocket()
    asyncio.run(run_python_interactive("print('hi')\n", ws))
    output = "".join(ws.sent)
    assert "hi" in output
    assert "[Process exited]" in output
    assert ws.closed


def test_interactive_executor_surfaces_traceback_text():
    ws = FakeWebSocket()
    asyncio.run(run_python_interactive("raise ValueError('boom')\n", ws))
    assert "ValueError: boom" in "".join(ws.sent)


@pytest.fixture()
def feedback_file(tmp_path, monkeypatch):
    path = tmp_path / "feedback_store.json"
    monkeypatch.setattr(feedback_engine, "FEEDBACK_FILE", str(path))
    return path


def test_feedback_round_trip_and_stats(feedback_file):
    feedback_engine.save_feedback("syntax:missing colon", True)
    feedback_engine.save_feedback("syntax:missing colon", False)
    stats = feedback_engine.get_feedback_stats("syntax:missing colon")
    assert stats == {"total": 2, "correct": 1, "accuracy": 0.5}


def test_adjust_confidence_needs_minimum_samples(feedback_file):
    # Below 5 samples the base confidence is returned untouched.
    feedback_engine.save_feedback("k", False)
    assert feedback_engine.adjust_confidence(0.9, "k") == 0.9


def test_adjust_confidence_penalises_inaccurate_issue(feedback_file):
    for _ in range(5):
        feedback_engine.save_feedback("k", False)
    # accuracy 0 -> multiplier 0.5
    assert feedback_engine.adjust_confidence(0.8, "k") == pytest.approx(0.4)
