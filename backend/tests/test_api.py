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
    # POST /run-code and POST /feedback were unused by the frontend and
    # removed; execution happens over the WebSocket only.
    assert client.post("/run-code", json={"code": "print(1)"}).status_code == 404
    assert client.post(
        "/feedback", json={"issue_key": "x", "was_correct": True}
    ).status_code == 404


def test_websocket_runs_code_and_streams_output():
    with client.websocket_connect("/ws/run-code") as ws:
        ws.send_text("print('hello from acqr')\n")
        received = ""
        while "[Process exited]" not in received:
            received += ws.receive_text()
    assert "hello from acqr" in received
