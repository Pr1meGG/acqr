import asyncio
import hashlib
import json
import logging
import os
import re
import time
from threading import Lock
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

# google.generativeai is imported lazily inside generate_llm_insights:
# it is a heavy SDK (grpc + googleapiclient) and the serverless cold
# start should not pay for it when no GEMINI_API_KEY is configured.

load_dotenv()

logger = logging.getLogger(__name__)

CACHE_LIMIT = 128
_CACHE_LOCK = Lock()
CACHE_TTL_SECONDS = 300
AI_TIMEOUT_SECONDS = 5


class _Issue(BaseModel):
    line: int = Field(ge=1)
    type: Literal["syntax", "runtime", "logical", "lint"]
    message: str = Field(min_length=1)
    root_cause: str | None = None
    severity: Literal["low", "medium", "high"] = "medium"
    confidence: float = Field(default=0.9, ge=0, le=1, allow_inf_nan=False)


class _Change(BaseModel):
    line_start: int = Field(ge=1)
    line_end: int
    replacement: str


class _Patch(BaseModel):
    type: Literal["patch"]
    changes: list[_Change] = Field(min_length=1)


class _Review(BaseModel):
    issues: list[_Issue]
    fix: _Patch | None = None
    explanation: str | None = None
    suggestion: str | None = None


async def _generate(model, prompt: str):
    response = await asyncio.wait_for(
        model.generate_content_async(
            prompt,
            generation_config={"response_mime_type": "application/json"},
            request_options={"timeout": AI_TIMEOUT_SECONDS},
        ),
        timeout=AI_TIMEOUT_SECONDS,
    )
    return response.text


_AI_CACHE: dict[str, tuple[float, _Review]] = {}


def generate_llm_insights(code: str, static_issues: list | None = None):
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    cache_key = hashlib.sha256(code.encode("utf-8")).hexdigest()
    with _CACHE_LOCK:
        cached = _AI_CACHE.get(cache_key)
    if cached and time.monotonic() - cached[0] < CACHE_TTL_SECONDS:
        # Patch validation may repair a replacement in place.
        return cached[1].model_dump()

    static_issues_text = ""
    if static_issues:
        static_issues_text = "Static analysis found the following issues (may be incomplete or partially incorrect):\n"
        for issue in static_issues:
            static_issues_text += f"- Line {issue.get('line')}: {issue.get('message')} (Type: {issue.get('type', 'syntax')})\n"
        static_issues_text += "Use this only as a hint. Independently analyze the code for additional issues.\n"

    prompt = f"""You are an expert Python code reviewer and debugger.

Your task is to deeply analyze the given Python code, identify issues, determine the real root cause, generate a precise minimal fix, and explain it like a senior developer.
{static_issues_text}
Return ONLY valid JSON. No markdown, no backticks, no extra text.

---

Return JSON in this exact format:

{{
"issues": [
{{
"type": "syntax | runtime | logical | lint",
"message": "clear and specific description",
"root_cause": "actual underlying cause of the issue",
"line": number,
"severity": "low | medium | high",
"confidence": 0.0-1.0
}}
],
"fix": {{
"type": "patch",
"changes": [
{{
"line_start": number,
"line_end": number,
"replacement": "corrected line of code"
}}
]
}},
"explanation": "clear, concise explanation of what was wrong and why the fix works",
"suggestion": "practical improvement suggestion based on best practices"
}}

---

STRICT RULES:

* Think step-by-step internally before answering, but DO NOT output reasoning steps
* DO NOT rewrite the entire code
* ONLY modify necessary lines
* Preserve indentation EXACTLY
* Maintain original logic unless it is incorrect
* Line numbers must match the input
* Fix must directly resolve the root cause, not just symptoms
* If multiple issues exist, return all of them
* If unsure, choose the safest minimal fix
* NEVER return empty fields
* NEVER wrap JSON in markdown

---

REASONING GUIDELINES:

* Distinguish between syntax, runtime, and logical errors
* Prefer minimal, surgical fixes over large rewrites
* Do not introduce new complexity
* Avoid unnecessary refactoring unless required to fix the issue
* If a variable/function is undefined, identify where it should come from
* If division by zero or similar, correct logic safely

---

Now analyze this code:

{code}
"""

    try:
        import google.generativeai as genai

        genai.configure(api_key=api_key)
        model = genai.GenerativeModel("gemini-2.5-flash")
        raw_text = asyncio.run(_generate(model, prompt))
        if not raw_text:
            return None

        cleaned = re.sub(r"^```json\s*", "", raw_text.strip())
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
        review = _Review.model_validate(json.loads(cleaned), strict=True)
        last_line = len(code.splitlines())
        if any(issue.line > last_line for issue in review.issues):
            return None
        if review.fix and any(
            not change.line_start <= change.line_end <= last_line
            for change in review.fix.changes
        ):
            return None
    except Exception as exc:
        # SDK failures and validation messages can contain user code or secrets.
        logger.warning("Skipping Gemini review (%s)", type(exc).__name__)
        return None

    with _CACHE_LOCK:
        _AI_CACHE.pop(cache_key, None)
        if len(_AI_CACHE) >= CACHE_LIMIT:
            _AI_CACHE.pop(next(iter(_AI_CACHE)))
        _AI_CACHE[cache_key] = (time.monotonic(), review)
    return review.model_dump()
