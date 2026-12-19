"""Vercel serverless entrypoint.

Vercel's Python runtime loads the top-level ``app`` ASGI instance from
this file. The real application lives in ``backend/main.py`` (the same
app uvicorn serves locally and in Docker); here it is mounted under
``/api`` so the deployed frontend can call same-origin routes such as
``POST /api/analyze`` and ``POST /api/run-code`` with no CORS and no
separate backend host.

The WebSocket route (``/api/ws/run-code``) is part of the mounted app
but serverless functions do not hold WebSocket connections open the way
uvicorn does, so the deployed frontend uses the HTTP run endpoint.
Interactive ``input()`` remains a local/Docker feature.
"""

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import FastAPI  # noqa: E402

from main import app as _backend_app  # noqa: E402

app = FastAPI(title="acqr")
app.mount("/api", _backend_app)
