<div align="center">

<img src="frontend/public/logo/lockup.svg" alt="acqr" width="320" />

### A quiet tutor for Python.

Paste a few lines, press **Review my code**. acqr lists what it finds,
severity first — the line, what is wrong in plain words, and a fix you can
apply or ignore. It does not write the program for you. A separate **Run**
button executes the snippet in the built-in terminal without a review.

**[Frontend demo](https://acqr-kappa.vercel.app)** — this shows the UI, but
no backend is deployed behind it yet, so Review and Run will not work for
visitors there. To use the tutor, run the backend locally (below) or deploy
it and build the frontend with `VITE_API_URL` pointing at it.

[![CI](https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml/badge.svg)](https://github.com/Pr1meGG/acqr/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

<img src="docs/hero.gif" alt="acqr workspace: Monaco editor, tutor pane, and terminal" width="760" />

</div>

## How it works

```
React + Monaco (frontend/)          FastAPI (backend/)
  editor, lesson pane,      ──POST /analyze──▶  analysis pipeline
  xterm terminal            ◀── issues JSON ──
                            ──WS /ws/run-code─▶ subprocess executor
                            ◀── streamed output (input() works)
```

Analysis is deterministic first, AI second:

1. **Syntax gate** — `ast.parse` plus a regex structural scanner (missing
   colons, unclosed brackets, `===`, `=` vs `==` in conditions). If the code
   does not parse, these results return immediately; linting broken code
   would only add noise.
2. **Heuristics** — line/AST checks for common beginner mistakes: division
   by zero, `while True` with no exit, mutable default arguments, shadowing
   built-ins, unused variables, `x = items.append(...)`, unsafe division,
   float list indices, and similar.
3. **Pylint** — run as a subprocess, filtered to a small set of error ids
   (syntax, import, undefined/used-before-assignment). Everything else
   pylint reports is dropped on purpose; beginners do not need style nits.
4. **Gemini (optional)** — if `GEMINI_API_KEY` is set, Gemini reviews the
   same code and its issues merge into the deterministic ones by
   `(line, type)`. It can improve wording, but it never overwrites a
   deterministic fix. Without a key this layer is skipped and everything
   else works the same. Responses are cached in memory for 5 minutes.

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
| `WS /ws/run-code` | Send the code as one text message; stdout/stderr stream back, and further messages are fed to the process as stdin, so `input()` works. Ends with `[Process exited]`. |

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

Open http://localhost:5173. The frontend talks to `http://localhost:8000`
by default; set `VITE_API_URL` (see `frontend/.env.example`) if your
backend is elsewhere. Vite inlines it at build time.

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
in the image; run it with `npm run dev` or deploy `frontend/dist` anywhere
static, with `VITE_API_URL` pointing at the backend.

## Project structure

```
backend/
  main.py                 FastAPI app, CORS, health route
  routers/review.py       /analyze and /ws/run-code
  models/schemas.py       request models
  services/
    analyzer.py           AST → heuristics → pylint → optional Gemini merge
    ai_explainer.py       Gemini call + in-memory cache (optional layer)
    executor.py           subprocess runner behind the terminal WebSocket
    feedback_engine.py    confidence adjustment from recorded feedback
  tests/                  pytest suite + 100-snippet fixture corpus
frontend/
  src/App.jsx             editor + tutor pane layout, review/run wiring
  src/components/         IssueCard, InteractiveTerminal (xterm, lazy-loaded)
docs/hero.gif             README demo recording
Dockerfile, docker-compose.yml, .github/workflows/ci.yml
```

## Limitations, honestly

- **The executor is not a sandbox.** Code from the terminal runs in a
  subprocess as the server user, with a 60-second timeout and no CPU,
  memory, filesystem, or network limits. Fine for running your own
  snippets locally; do not expose it to untrusted traffic as-is.
- **CORS is wide open** (`allow_origins=["*"]`) and there is **no auth**.
  That matches a local/demo setup with no accounts or cookies, nothing more.
- **No hosted backend.** The Vercel deployment is the static frontend only
  and `VITE_API_URL` is not set there, so it falls back to
  `http://localhost:8000` in the visitor's browser. Review and Run need a
  backend you run or deploy yourself.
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
