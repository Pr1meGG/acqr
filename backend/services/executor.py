"""Run user code in a subprocess for the interactive terminal.

This is NOT a hardened sandbox: code runs as the server user with no
CPU/memory/network limits. The WebSocket runner (local/Docker) allows
60 seconds and interactive input(); the HTTP runner used by the
serverless demo caps runs at 8 seconds with no stdin. Neither is real
isolation (container/VM per run, no network, quotas) — the HTTP caps
only bound how long a single public request can burn.
"""

import asyncio
import os
import subprocess
import sys
import tempfile

from fastapi import WebSocket, WebSocketDisconnect


async def run_python_interactive(code: str, websocket: WebSocket):
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".py", mode="w", encoding="utf-8") as tmp:
            tmp.write(code)
            tmp_path = tmp.name

        process = await asyncio.create_subprocess_exec(
            sys.executable, "-u", tmp_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT
        )

        async def read_stdout():
            try:
                while True:
                    data = await process.stdout.read(1024)
                    if not data:
                        break
                    await websocket.send_text(data.decode("utf-8", errors="replace"))
            except Exception:
                pass

        async def read_websocket():
            try:
                while True:
                    data = await websocket.receive_text()
                    if data and process.returncode is None:
                        process.stdin.write(data.encode("utf-8"))
                        await process.stdin.drain()
            except WebSocketDisconnect:
                pass
            except Exception:
                pass

        stdout_task = asyncio.create_task(read_stdout())
        ws_task = asyncio.create_task(read_websocket())

        try:
            await asyncio.wait_for(process.wait(), timeout=60)
        except asyncio.TimeoutError:
            process.kill()
            try:
                await websocket.send_text("\n\n[TimeoutError: Execution exceeded 60s limit.]")
            except:
                pass

        await asyncio.sleep(0.1)
        stdout_task.cancel()
        ws_task.cancel()
        
        try:
            await websocket.send_text("\n[Process exited]")
            await websocket.close()
        except:
            pass

    except Exception as e:
        try:
            await websocket.send_text(f"\nSystemError: {str(e)}")
            await websocket.close()
        except:
            pass
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)



# --- HTTP execution (serverless / deployed mode) ---------------------------
# Same subprocess idea as the WebSocket runner, but one request/response:
# no stdin, so input() hits EOF immediately instead of hanging. Limits
# are tighter because this path is exposed on the public demo.

HTTP_RUN_TIMEOUT_SECONDS = 8
HTTP_RUN_MAX_CODE_CHARS = 20_000
HTTP_RUN_MAX_OUTPUT_CHARS = 20_000


def _truncate(text: str) -> str:
    if len(text) <= HTTP_RUN_MAX_OUTPUT_CHARS:
        return text
    return text[:HTTP_RUN_MAX_OUTPUT_CHARS] + "\n[output truncated]"


def run_python_http(code: str) -> dict:
    """Run code once and return captured output as a JSON-able dict."""
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            delete=False, suffix=".py", mode="w", encoding="utf-8"
        ) as tmp:
            tmp.write(code)
            tmp_path = tmp.name

        try:
            result = subprocess.run(
                [sys.executable, "-u", tmp_path],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=HTTP_RUN_TIMEOUT_SECONDS,
                cwd=tempfile.gettempdir(),
            )
            stdout, stderr = result.stdout, result.stderr
            exit_code, timed_out = result.returncode, False
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            exit_code, timed_out = None, True

        note = None
        if timed_out:
            note = f"Execution stopped after {HTTP_RUN_TIMEOUT_SECONDS} seconds."
        elif "EOFError" in stderr:
            note = (
                "This program asked for input with input(), which the "
                "deployed demo cannot provide. Run acqr locally (or via "
                "Docker) for the interactive terminal."
            )

        return {
            "stdout": _truncate(stdout.replace(tmp_path, "<your_file>")),
            "stderr": _truncate(stderr.replace(tmp_path, "<your_file>")),
            "exit_code": exit_code,
            "timed_out": timed_out,
            "note": note,
        }
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
