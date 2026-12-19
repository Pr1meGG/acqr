"""Shared test setup.

The backend uses top-level imports (`from services.analyzer import ...`),
so backend/ itself has to be on sys.path — same as when uvicorn runs there.

GEMINI_API_KEY is forced empty *before* any backend module is imported so
the optional AI layer is always skipped: the suite is deterministic and
makes no network calls, even on a machine that has a real key in .env
(load_dotenv does not override an already-set variable).
"""

import os
import sys
from pathlib import Path

os.environ["GEMINI_API_KEY"] = ""

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
