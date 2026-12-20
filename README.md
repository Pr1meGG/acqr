<div align="center">
  <img src="frontend/public/logo/lockup.svg" alt="ACQR · Code Review" width="340" />

  <h1>ACQR · A Python tutor in the editor</h1>

  <p>Find the line that went wrong, understand the cause, and try a fix.</p>

  <p>
    <a href="https://acqr-kappa.vercel.app"><strong>Open the live demo</strong></a> ·
    <a href="#review-workflow">Review workflow</a> ·
    <a href="#quickstart">Quickstart</a> ·
    <a href="#api">API</a> ·
    <a href="#project-structure">Project structure</a>
  </p>

  <a href="https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml/badge.svg" /></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/License-MIT-blue.svg" /></a>
</div>

ACQR reviews short Python programs with Python's parser, targeted rules and Pylint.
Each finding points to a line and explains what to check next. The core review
works without an API key. Gemini can add explanations and further findings.

> [!IMPORTANT]
> Both **Run** and **Review my code** execute the snippet on the server.
> Use trusted examples only. Keep secrets and private code out of the public demo.
> When Gemini is enabled, the backend may send the snippet to Google.

<p align="center">
  <img src="docs/hero.gif" alt="Reviewing a Python snippet in the Monaco editor with tutor feedback and terminal output" width="860" />
</p>

## Try a review

1. Open the [demo](https://acqr-kappa.vercel.app) and select **Missing colon**.
2. Choose **Review my code** or press **Ctrl+Enter** (**⌘+Enter** on macOS).
3. Select the issue to jump to its line. Compare the proposed change with the original, then choose **Apply fix**.
4. Review again to check the result. Use **Run** to execute a snippet without requesting feedback.

The tutor sorts findings by severity and line. Editing the snippet invalidates
the previous patch. Applied changes can be undone in the editor.

## Review workflow

The React client sends a snapshot of the editor to FastAPI. Analysis and
execution are separate requests. Calling the analysis API alone does not run the program.

```mermaid
flowchart TD
    Editor["Monaco editor"] -->|Review my code| Review["POST /analyze"]
    Review --> Parse{"Valid Python syntax?"}
    Parse -->|No| Syntax["Parser error and structural hints"]
    Parse -->|Yes| Rules["AST and pattern checks"]
    Rules --> Lint{"Usable Pylint report?"}
    Lint -->|Yes| Selected["Selected lint findings"]
    Lint -->|No| Names["Symbol table and AST name checks"]
    Selected --> Key{"Gemini key set?"}
    Names --> Key
    Key -->|No| Merge["Merge findings and check patches"]
    Key -->|Yes| Model["Optional Gemini review"]
    Model -->|Valid response| Merge
    Model -->|Timeout or failure| Merge
    Syntax --> Tutor["Tutor panel"]
    Merge --> Tutor
    Tutor -->|After review| Execute["Run the reviewed snapshot"]
    Editor -->|Run only| Execute
    Execute --> HTTP["Vercel · HTTP"]
    Execute --> WS["Local or Docker · WebSocket"]
    HTTP --> Terminal["Terminal output"]
    WS --> Terminal
```

### What works without Gemini?

| Example | Local finding | Suggested action |
| --- | --- | --- |
| `if ready` followed by an indented block | Missing colon | Preview the colon insertion. |
| `print(left, right)` with neither name defined | Two undefined names on one line | Check each spelling or define the values. |
| `print(1 / (-0.0))` | Division by zero | Decide how the program should handle zero. |
| `def add(x, items=[]):` with a body that appends to `items` | A default list persists across calls | Create a fresh list inside the function. |

- **Syntax errors** return before Pylint or Gemini runs. The structural scanner can add hints for broken code.
- **Pylint** contributes syntax, import, use-before-assignment and undefined-name diagnostics. If the report is unavailable or malformed, the fallback checks undefined names. It skips ambiguous cases such as wildcard imports and dynamic namespace updates.
- **Gemini** has a five-second generation timeout. Invalid responses and provider failures leave local findings available. Each process caches up to 128 validated reviews for five minutes.
- **Patches** are optional. For parseable input, ACQR checks that the edited code still parses. For broken input, it attempts local repairs. Passing a syntax check does not establish that the program behaves as intended.

## Quickstart

Use Python 3.12 and Node.js 22, matching [CI](.github/workflows/ci.yml).
Start each terminal in the repository root.

**Terminal 1 · FastAPI**

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
uvicorn main:app --reload --port 8000
```

**Terminal 2 · React and Vite**

```bash
cd frontend
npm ci
npm run dev
```

Open [the editor](http://localhost:5173) and check [backend health](http://localhost:8000/).
For a containerized backend, run `docker compose up --build` from the repository
root instead of the first terminal's commands. Start the frontend separately.

### Configuration

| Variable | Where to set it | Behavior |
| --- | --- | --- |
| `GEMINI_API_KEY` | Backend environment or `backend/.env` | Leave unset or empty for deterministic reviews. Docker Compose reads the variable from the shell or the Compose environment. |
| `VITE_API_URL` | Frontend build environment | Defaults to `http://localhost:8000` in development and same-origin `/api` in production. An explicit backend URL switches the terminal to WebSocket mode. |

To force a local run without Gemini, start the backend with
`GEMINI_API_KEY='' uvicorn main:app --port 8000` from the activated backend environment.
Keep the key on the server. Never put it in a `VITE_` variable.

## API

Use `http://localhost:8000` locally or `https://acqr-kappa.vercel.app/api` on Vercel.
Both HTTP POST routes accept a JSON `code` string of up to 20,000 characters.

| Endpoint | Result |
| --- | --- |
| `GET /` | Service name and health status |
| `POST /analyze` | An `errors` array with line, message, explanation, source, severity, confidence and optional patch |
| `POST /run-code` | `stdout`, `stderr`, `exit_code`, `timed_out` and `note`. Eight-second limit, no interactive input |
| `WS /ws/run-code` | Local or Docker terminal. Send code first, then input messages. Output streams back for up to 60 seconds |

### Check the analysis endpoint

```bash
curl -sS http://localhost:8000/analyze \
  -H 'Content-Type: application/json' \
  -d '{"code":"print(6 * 7)"}'
```

With Gemini disabled, the expected response is `{"errors":[]}`.
Send the same body to `/run-code` to get `42` on standard output.

## Project structure

```text
acqr/
├── api/index.py                  Vercel entry point mounting FastAPI at /api
├── backend/
│   ├── main.py                   Application, health route and CORS
│   ├── models/schemas.py         Request validation
│   ├── routers/review.py         Analysis and execution routes
│   ├── services/
│   │   ├── analyzer.py           Syntax checks, heuristics, linting and merge
│   │   ├── offline.py            Undefined names when Pylint fails
│   │   ├── ai_explainer.py       Gemini requests, validation and cache
│   │   ├── executor.py           HTTP and WebSocket subprocess runners
│   │   └── feedback_engine.py    Confidence adjustment
│   └── tests/                    Unit tests, API tests and snippet fixtures
├── frontend/src/
│   ├── App.jsx                   Editor, review state and execution
│   ├── components/               Issue cards and xterm terminal
│   └── lib/                      API routing and issue utilities
├── docs/hero.gif                 Workspace demo
├── .github/workflows/ci.yml      Backend tests, frontend lint and build
├── Dockerfile                    Backend image
├── docker-compose.yml            Local backend service
├── requirements.txt              Vercel Python dependencies
└── vercel.json                   Frontend build and API rewrites
```

## Tests and deployment

From the repository root after setup, run the same checks as CI.

```bash
(cd backend && .venv/bin/python -m pytest tests/ -q)
(cd frontend && npm run lint && npm run build)
```

The backend suite clears the Gemini key and simulates provider failures.
It covers the API, execution, fallback behavior and a 100-snippet fixture corpus.
See [degraded analysis tests](backend/tests/test_degraded_analysis.py) and
[offline name checks](backend/tests/test_offline.py).

Vercel builds the frontend into `frontend/dist` and routes `/api/*` to
[the Python function](api/index.py). Keep root Python dependencies aligned
with [backend requirements](backend/requirements.txt). The deployed terminal
uses HTTP, so programs that call `input()` need the local WebSocket setup.

## Limits and safe use

- The executor runs subprocesses with the service account's permissions. Time and output limits provide no filesystem or network isolation. Isolate execution, restrict access and add rate limits before accepting untrusted code.
- The demo allows cross-origin requests and has no authentication. Serverless instances do not share review caches or feedback state.
- Heuristics may miss guards or flag valid code. The fallback may overlook a name bound in an unrelated scope. Confidence adjustments require recorded feedback, which the UI currently does not collect.

## License

Released under the [MIT License](LICENSE).
