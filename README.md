<div align="center">

<img src="frontend/public/logo/lockup.svg" alt="acqr" width="320" />

### A quiet tutor for Python.

Paste a few lines, press **Review my code**. acqr lists what it finds,
severity first — the line, what is wrong in plain words, and a fix you can
apply or ignore. It does not write the program for you. A separate **Run**
button executes the snippet in the built-in terminal without a review.

**[Live demo](https://acqr-kappa.vercel.app)** — Review and Run both work
there. The frontend and the FastAPI backend deploy together on Vercel: the
backend runs as a Python serverless function under `/api` (see
`api/index.py`), so there is no separate backend host and no spin-up wait.
One difference from local: the deployed Run is one-shot HTTP execution
(8-second cap, no stdin), so `input()` only works in the local/Docker
WebSocket terminal.

[![CI](https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml/badge.svg)](https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

<img src="docs/hero.gif" alt="acqr workspace: Monaco editor, tutor pane, and terminal" width="760" />

</div>

## How it works

```
React + Monaco (frontend/)          FastAPI (backend/)
  editor, tutor pane,       ──POST /analyze──▶  analysis pipeline
  xterm terminal            ◀── issues JSON ──
                            ──POST /run-code─▶ subprocess executor (deployed)
                            ──WS /ws/run-code─▶ subprocess executor (local,
                                                 streamed, input() works)
```

On Vercel the same FastAPI app is mounted under `/api` by
`api/index.py` and the frontend calls it same-origin; locally uvicorn
serves it on port 8000 and the frontend talks to that instead.

Analysis is deterministic first, AI second:

1. **Syntax gate** — if `ast.parse` fails, a structural scanner looks for
   additional problems such as missing colons or unclosed brackets.
   Syntax errors return immediately, before linting or AI review.
2. **Heuristics** — line/AST checks for common beginner mistakes: division
   by zero, `while True` with no exit, mutable default arguments, shadowing
   built-ins, unused variables, `x = items.append(...)`, unsafe division,
   float list indices, and similar.
3. **Pylint** — run as a subprocess, filtered to a small set of error ids
   (syntax, import, undefined/used-before-assignment). Everything else
   pylint reports is dropped on purpose; beginners do not need style nits.
   If Pylint fails or returns an unreadable report, Python's symbol table
   and AST still catch undefined names. This fallback skips ambiguous cases
   such as wildcard imports and dynamic namespace updates. It can miss a
   reference if an unrelated scope binds the same name.
4. **Gemini (optional)** — without `GEMINI_API_KEY`, analysis uses local
   checks only. The Gemini generation request has a five-second timeout.
   SDK errors and invalid responses leave the local findings intact.
   The in-memory cache holds up to 128 validated reviews for five minutes.

Every suggested fix is re-parsed with `ast` before it is offered, so a fix
that would break previously-valid code is discarded instead of shown.

The UI lists every issue, sorted by severity then line, with a severity
tally and line chips that highlight and reveal the problem line in the
editor. Selecting an issue shows its tutor card and a diff preview of the
suggested fix; applying a fix is a normal editor edit, so Ctrl+Z undoes it,
and applying is blocked if the code changed since the review. Three broken
example chips (missing colon, mutable default, `append()` returning `None`)
load snippets that trip real checks. Review also runs the code in the
terminal once the review succeeds; the standalone **Run** button runs it
without reviewing. Ctrl+Enter (⌘+Enter on macOS) triggers a review from
anywhere, including inside the editor. On load the frontend pings the
backend health route once and the status bar shows whether the tutor
service is reachable. On small screens the workspace becomes Code / Tutor /
Output tabs with the Run and Review actions pinned at the bottom.

## API

| Route | What it does |
| --- | --- |
| `GET /` | Health check: `{"status": "ok", ...}` |
| `POST /analyze` | Body `{"code": "..."}` → `{"errors": [...]}`. Each issue has `line`, `type`, `error`, `short_explanation`, `explanation`, `suggestion`, `fix` (nullable), `severity`, `confidence`, `source`. Clean code returns an empty list. |
| `POST /run-code` | Body `{"code": "..."}` → `{"stdout", "stderr", "exit_code", "timed_out", "note"}`. One-shot execution for the deployed demo: 8-second cap, no stdin, so `input()` returns a note instead of hanging. |
| `WS /ws/run-code` | Local/Docker only. Send the code as one text message; stdout/stderr stream back, and further messages are fed to the process as stdin, so `input()` works. Ends with `[Process exited]`. |

On the Vercel deployment these live under `/api` (`POST /api/analyze`,
`POST /api/run-code`, `GET /api/`). Code payloads are capped at 20,000
characters.

## Run it locally

Needs Python 3.12 and Node 22 (Vite 8 wants a recent Node).

Backend:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Optional: copy `backend/.env.example` to `backend/.env` and set
`GEMINI_API_KEY` to enable the Gemini layer. Without it, analysis is
deterministic-only.

Frontend (second terminal):

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. In dev the frontend talks to
`http://localhost:8000`; a production build with no configuration calls
same-origin `/api` (the Vercel function). Set `VITE_API_URL` (see
`frontend/.env.example`) to point at a backend elsewhere — that also
switches Run back to the WebSocket terminal. Vite inlines it at build
time.

### Tests

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest tests/ -q
```

The suite runs without a Gemini key and without network: analyzer unit
tests, API smoke tests, executor/feedback tests, and a crash-guard pass
over a 100-snippet corpus in `tests/fixtures/snippets_100.txt`.

### Docker (backend only)

```bash
docker compose up --build
```

Publishes the API on http://localhost:8000. `GEMINI_API_KEY` is passed
through from your shell if set. The frontend is a static build and is not
in the image; run it with `npm run dev`, or deploy the whole repo to
Vercel (`vercel.json` builds the frontend and routes `/api` to the
Python function; set `GEMINI_API_KEY` in the Vercel project to enable
the Gemini layer there).

## Project structure

```
api/index.py              Vercel serverless entry: mounts backend app at /api
vercel.json               frontend build + /api routing
requirements.txt          serverless function deps (backend minus uvicorn)
backend/
  main.py                 FastAPI app, CORS, health route
  routers/review.py       /analyze, /run-code, /ws/run-code
  models/schemas.py       request models
  services/
    analyzer.py           AST → heuristics → pylint → optional Gemini merge
    offline.py            undefined-name checks when Pylint is unavailable
    ai_explainer.py       Gemini call + in-memory cache (optional layer)
    executor.py           subprocess runners (HTTP one-shot + WS terminal)
    feedback_engine.py    confidence adjustment from recorded feedback
  tests/                  pytest suite + 100-snippet fixture corpus
frontend/
  src/App.jsx             editor + tutor pane layout, review/run wiring
  src/components/         IssueCard, InteractiveTerminal (xterm, lazy-loaded)
docs/hero.gif             README demo recording
Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## Limitations, honestly

- **The executor is not a sandbox.** Code runs in a subprocess as the
  server/function user with no CPU, memory, filesystem, or network
  limits beyond the clock: 60 seconds for the local WebSocket terminal,
  8 seconds (plus code/output size caps) for the deployed HTTP runner.
  That bounds a single request; it is not isolation. A determined
  snippet can still read whatever the function can read, so treat the
  public demo accordingly.
- **CORS is wide open** (`allow_origins=["*"]`) and there is **no auth**
  or rate limiting. That matches a demo with no accounts or cookies,
  nothing more.
- **Serverless execution is one-shot.** The deployed demo runs code over
  HTTP, so there is no interactive stdin: `input()` gets EOF and a note
  pointing at the local setup. The Gemini cache and feedback store are
  per-instance memory on Vercel and reset on cold starts.
- **Heuristics can be wrong.** They are regex/AST pattern checks, e.g.
  any division by a variable is flagged as "unsafe division" even when
  you already checked it elsewhere. Treat them as hints.
- **Pylint coverage is deliberately narrow** (four message ids), so whole
  classes of lint problems are never reported.
- **Feedback-based confidence adjustment is dormant.** `feedback_engine`
  can adjust issue confidence from a `feedback_store.json`, but no UI
  collects feedback right now, so in practice confidence is unadjusted.
- **`google-generativeai` is deprecated upstream** in favour of
  `google-genai`. The Gemini layer still uses the old SDK; migrating it
  is future work, and it only matters when a key is configured.

## License

MIT — see [LICENSE](LICENSE).
