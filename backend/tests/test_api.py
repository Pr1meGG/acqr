"""API smoke tests via TestClient. No network, no GEMINI_API_KEY."""

from fastapi.testclient import TestClient

from main import app

client = TestClient(app)


def test_health_root():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "acqr-backend"}


def test_analyze_syntax_error_happy_path():
    response = client.post("/analyze", json={"code": "if x > 5\n    print(x)\n"})
    assert response.status_code == 200
    (issue,) = response.json()["errors"]
    assert issue["line"] == 1
    assert issue["type"] == "syntax"
    assert issue["fix"]["changes"][0]["replacement"] == "if x > 5:"


def test_analyze_clean_code_returns_empty_errors():
    response = client.post("/analyze", json={"code": "x = 1\nprint(x)\n"})
    assert response.status_code == 200
    assert response.json() == {"errors": []}


def test_analyze_rejects_missing_code_field():
    response = client.post("/analyze", json={})
    assert response.status_code == 422


def test_analyze_rejects_non_string_code():
    response = client.post("/analyze", json={"code": 123})
    assert response.status_code == 422


def test_removed_routes_are_gone():
    # POST /feedback was unused by the frontend and removed.
    assert client.post(
        "/feedback", json={"issue_key": "x", "was_correct": True}
    ).status_code == 404


def test_run_code_http_prints_and_exits_zero():
    response = client.post("/run-code", json={"code": "print('hello from acqr')\n"})
    assert response.status_code == 200
    body = response.json()
    assert body["stdout"] == "hello from acqr\n"
    assert body["stderr"] == ""
    assert body["exit_code"] == 0
    assert body["timed_out"] is False
    assert body["note"] is None


def test_run_code_http_reports_stderr_and_exit_code():
    response = client.post(
        "/run-code", json={"code": "raise ValueError('boom')\n"}
    )
    body = response.json()
    assert body["exit_code"] == 1
    assert "ValueError: boom" in body["stderr"]


def test_run_code_http_input_gets_clear_note_not_hang():
    response = client.post(
        "/run-code", json={"code": "name = input('name? ')\nprint(name)\n"}
    )
    body = response.json()
    assert body["timed_out"] is False
    assert "input()" in body["note"]
    assert "locally" in body["note"]


def test_run_code_http_rejects_oversized_code():
    response = client.post("/run-code", json={"code": "x = 1\n" * 5000})
    assert response.status_code == 422


def test_websocket_runs_code_and_streams_output():
    with client.websocket_connect("/ws/run-code") as ws:
        ws.send_text("print('hello from acqr')\n")
        received = ""
        while "[Process exited]" not in received:
            received += ws.receive_text()
    assert "hello from acqr" in received
