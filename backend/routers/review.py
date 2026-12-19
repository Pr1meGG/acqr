from fastapi import APIRouter, WebSocket

from models.schemas import CodeRequest
from services.analyzer import analyze_code
from services.executor import run_python_interactive

router = APIRouter()


@router.post("/analyze")
def analyze(request: CodeRequest):
    return analyze_code(request.code)


@router.websocket("/ws/run-code")
async def ws_run_code(websocket: WebSocket):
    await websocket.accept()
    code = await websocket.receive_text()
    await run_python_interactive(code, websocket)
