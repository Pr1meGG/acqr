from fastapi import APIRouter, WebSocket

from models.schemas import CodeRequest
from services.analyzer import analyze_code
from services.executor import run_python_http, run_python_interactive

router = APIRouter()


@router.post("/analyze")
def analyze(request: CodeRequest):
    return analyze_code(request.code)


@router.post("/run-code")
def run_code(request: CodeRequest):
    """One-shot HTTP execution for the serverless demo.

    No stdin: input() gets EOF and the response explains that the
    interactive terminal is a local/Docker feature. Capped at
    8 seconds; see services/executor.py.
    """
    return run_python_http(request.code)


@router.websocket("/ws/run-code")
async def ws_run_code(websocket: WebSocket):
    await websocket.accept()
    code = await websocket.receive_text()
    await run_python_interactive(code, websocket)
