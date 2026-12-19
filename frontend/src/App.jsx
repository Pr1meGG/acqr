import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import IssueCard, { SeverityPill } from "./components/IssueCard";
import { severityOf } from "./lib/issues";
// xterm is heavy and only needed after the first review.
const InteractiveTerminal = lazy(() => import("./components/InteractiveTerminal"));

const API_BASE_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";
const GITHUB_URL = "https://github.com/Pr1meGG/acqr";
const IS_MAC =
  typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

const SAMPLE = `# Paste your Python here, or try a broken example on the right.
def greet(name):
    return f"Hello, {name}!"

print(greet("world"))
`;

// Each example trips a real check in the backend analyzer.
const EXAMPLES = [
  {
    label: "Missing colon",
    code: `def greet(name)
    return f"Hello, {name}!"

print(greet("world"))
`,
  },
  {
    label: "Mutable default",
    code: `def add_item(item, basket=[]):
    basket.append(item)
    return basket

print(add_item("pen"))
print(add_item("book"))
`,
  },
  {
    label: "append() returns None",
    code: `cart = ["pen"]
cart = cart.append("book")
print(cart)
`,
  },
];

const SEVERITY_RANK = { high: 0, medium: 1, low: 2 };

function defineTheme(monaco) {
  monaco.editor.defineTheme("acqr-dark", {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "keyword", foreground: "A78BFA" },
      { token: "keyword.control", foreground: "A78BFA" },
      { token: "string", foreground: "A7C4A0" },
      { token: "number", foreground: "E3B341" },
      { token: "comment", foreground: "5B6472", fontStyle: "italic" },
      { token: "type", foreground: "E6EAF2" },
      { token: "identifier", foreground: "D6DEE8" },
      { token: "delimiter", foreground: "8B94A3" },
      { token: "operator", foreground: "8B94A3" },
      { token: "annotation", foreground: "A78BFA" },
      { token: "tag", foreground: "A78BFA" },
    ],
    colors: {
      "editor.background": "#0A0C10",
      "editor.foreground": "#D6DEE8",
      "editorLineNumber.foreground": "#8B95A7",
      "editorLineNumber.activeForeground": "#9AA4B2",
      "editorCursor.foreground": "#E6EAF2",
      "editor.selectionBackground": "#22304A",
      "editor.inactiveSelectionBackground": "#1A2436",
      "editor.lineHighlightBackground": "#10141B",
      "editor.lineHighlightBorder": "#00000000",
      "editorIndentGuide.background1": "#1A2029",
      "editorIndentGuide.activeBackground1": "#2B333F",
      "editorWhitespace.foreground": "#232B36",
      "editorWidget.background": "#12161D",
      "editorWidget.border": "#2B333F",
      "editorSuggestWidget.background": "#12161D",
      "editorSuggestWidget.border": "#2B333F",
      "editorSuggestWidget.selectedBackground": "#1C232F",
      "editorHoverWidget.background": "#12161D",
      "editorHoverWidget.border": "#2B333F",
      "scrollbarSlider.background": "#232B3688",
      "scrollbarSlider.hoverBackground": "#2B333F99",
      "scrollbarSlider.activeBackground": "#39424F",
      "editorOverviewRuler.border": "#00000000",
      "editorOverviewRuler.background": "#0A0C10",
      "scrollbar.shadow": "#00000000",
      focusBorder: "#22D3EE",
    },
  });
}

export default function App() {
  const [code, setCode] = useState(SAMPLE);
  const [status, setStatus] = useState("idle"); // idle | reviewing | done | error
  const [result, setResult] = useState(null);
  const [reqError, setReqError] = useState("");
  const [apiState, setApiState] = useState("unknown"); // unknown | ok | down
  const [reviewedCode, setReviewedCode] = useState(null);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [applied, setApplied] = useState(() => new Set());
  const [consoleOpen, setConsoleOpen] = useState(false);
  const [runRequest, setRunRequest] = useState(null);
  const [termState, setTermState] = useState("idle"); // idle | running | exited | error
  const [mobileTab, setMobileTab] = useState("code"); // code | tutor | output
  const [cursor, setCursor] = useState({ line: 1, column: 1 });
  const [editorReady, setEditorReady] = useState(false);

  const editorRef = useRef(null);
  const decorationsRef = useRef([]);
  const abortRef = useRef(null);

  // One health ping on load so the status bar tells the truth up front.
  useEffect(() => {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 5000);
    fetch(`${API_BASE_URL}/`, { signal: controller.signal })
      .then((res) => setApiState(res.ok ? "ok" : "down"))
      .catch(() => setApiState("down"))
      .finally(() => clearTimeout(timeout));
    return () => {
      clearTimeout(timeout);
      controller.abort();
    };
  }, []);

  const loading = status === "reviewing";
  const stale = status === "done" && reviewedCode !== null && code !== reviewedCode;

  const { issues, notices } = useMemo(() => {
    const all = Array.isArray(result?.errors) ? result.errors : [];
    const real = all
      .filter((i) => i && i.type !== "system")
      .sort(
        (a, b) =>
          SEVERITY_RANK[severityOf(a)] - SEVERITY_RANK[severityOf(b)] ||
          (a.line || 0) - (b.line || 0),
      );
    return { issues: real, notices: all.filter((i) => i?.type === "system") };
  }, [result]);

  const selected = issues[Math.min(selectedIdx, Math.max(issues.length - 1, 0))];
  const counts = useMemo(() => {
    const c = { high: 0, medium: 0, low: 0 };
    for (const issue of issues) c[severityOf(issue)] += 1;
    return c;
  }, [issues]);

  const runAnalysis = useCallback(async () => {
    const snapshot = code;
    if (!snapshot.trim() || loading) return;

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const timeout = setTimeout(() => controller.abort("timeout"), 60_000);

    setStatus("reviewing");
    setReqError("");
    setResult(null);
    setApplied(new Set());
    setSelectedIdx(0);

    try {
      const res = await fetch(`${API_BASE_URL}/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: snapshot }),
        signal: controller.signal,
      });
      if (!res.ok) throw new Error(`http-${res.status}`);
      const data = await res.json();
      if (!Array.isArray(data?.errors)) throw new Error("bad-shape");
      setResult(data);
      setReviewedCode(snapshot);
      setStatus("done");
      setApiState("ok");
      setMobileTab("tutor");
      setConsoleOpen(true);
      setRunRequest((prev) => ({ id: (prev?.id ?? 0) + 1, code: snapshot }));
    } catch (err) {
      if (controller.signal.aborted && controller.signal.reason !== "timeout") {
        return; // superseded by a newer review
      }
      setStatus("error");
      setMobileTab("tutor");
      if (controller.signal.reason === "timeout") {
        setReqError(
          "The review took longer than 60 seconds and was stopped. Try a shorter snippet, or review again.",
        );
      } else if (String(err?.message).startsWith("http-")) {
        setApiState("ok");
        console.error("acqr review failed:", err);
        setReqError(
          `The tutor service returned an error (${err.message.replace("http-", "HTTP ")}). Try again in a moment.`,
        );
      } else {
        setApiState("down");
        console.error("acqr review failed:", err);
        setReqError(
          "Couldn't reach the tutor service. Check your connection and try again.",
        );
      }
    } finally {
      clearTimeout(timeout);
    }
  }, [code, loading]);

  // Ctrl/⌘+Enter reviews from anywhere, including inside Monaco (capture
  // phase so it wins over the editor's own Ctrl+Enter binding).
  const runRef = useRef(runAnalysis);
  useEffect(() => {
    runRef.current = runAnalysis;
  }, [runAnalysis]);
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();
        runRef.current();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, []);

  const runCode = useCallback(() => {
    if (!code.trim() || termState === "running") return;
    setConsoleOpen(true);
    setMobileTab("output");
    setRunRequest((prev) => ({ id: (prev?.id ?? 0) + 1, code }));
  }, [code, termState]);

  const jumpToLine = useCallback((line) => {
    setMobileTab("code");
    // Wait a frame so the editor pane is visible on mobile before revealing.
    requestAnimationFrame(() => {
      const editor = editorRef.current;
      if (!editor) return;
      editor.revealLineInCenter(line);
      editor.setPosition({ lineNumber: line, column: 1 });
      editor.focus();
    });
  }, []);

  const selectIssue = useCallback(
    (idx, jump) => {
      setSelectedIdx(idx);
      const line = issues[idx]?.line;
      if (jump && line >= 1) jumpToLine(line);
    },
    [issues, jumpToLine],
  );

  // Paint issue lines in the editor; the selected one gets the violet thread.
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const model = editor.getModel();
    const lineCount = model?.getLineCount() ?? 0;
    const decorations =
      status === "done" && !stale
        ? issues
            .filter((i) => i.line >= 1 && i.line <= lineCount)
            .map((issue, idx) => ({
              range: {
                startLineNumber: issue.line,
                startColumn: 1,
                endLineNumber: issue.line,
                endColumn: 1,
              },
              options: {
                isWholeLine: true,
                className:
                  idx === selectedIdx
                    ? "line-hit-selected"
                    : `line-hit-${severityOf(issue)}`,
                linesDecorationsClassName: `gutter-hit-${severityOf(issue)}`,
              },
            }))
        : [];
    decorationsRef.current = editor.deltaDecorations(
      decorationsRef.current,
      decorations,
    );
  }, [issues, selectedIdx, status, stale, editorReady]);

  const applyFix = useCallback(
    (issue) => {
      const changes = [...(issue.fix?.changes ?? [])]
        .filter((c) => typeof c?.replacement === "string" && c.line_start >= 1)
        .sort((a, b) => b.line_start - a.line_start);
      if (!changes.length) return;

      const editor = editorRef.current;
      const model = editor?.getModel();
      if (editor && model) {
        // executeEdits keeps Monaco's undo stack, so Ctrl+Z takes it back.
        editor.executeEdits(
          "acqr-fix",
          changes.map((c) => ({
            range: {
              startLineNumber: c.line_start,
              startColumn: 1,
              endLineNumber: Math.min(c.line_end, model.getLineCount()),
              endColumn: model.getLineMaxColumn(
                Math.min(c.line_end, model.getLineCount()),
              ),
            },
            text: c.replacement,
          })),
        );
        editor.focus();
      } else {
        const lines = code.split("\n");
        for (const c of changes) {
          lines.splice(c.line_start - 1, c.line_end - c.line_start + 1, c.replacement);
        }
        setCode(lines.join("\n"));
      }
      setApplied((prev) => new Set(prev).add(issue.issue_key || issue.error));
    },
    [code],
  );

  const loadExample = useCallback((example) => {
    setCode(example.code);
    setResult(null);
    setStatus("idle");
    setReqError("");
    setReviewedCode(null);
    setMobileTab("code");
    requestAnimationFrame(() => editorRef.current?.focus());
  }, []);

  const reset = useCallback(() => {
    abortRef.current?.abort();
    setCode(SAMPLE);
    setResult(null);
    setStatus("idle");
    setReqError("");
    setReviewedCode(null);
    setRunRequest(null);
    setTermState("idle");
    setConsoleOpen(false);
    setMobileTab("code");
  }, []);

  const handleMount = useCallback((editor) => {
    editorRef.current = editor;
    decorationsRef.current = [];
    setEditorReady(true);
    editor.onDidChangeCursorPosition((e) =>
      setCursor({ line: e.position.lineNumber, column: e.position.column }),
    );
  }, []);

  const statusText =
    status === "reviewing"
      ? "Reviewing…"
      : status === "error"
        ? "Review failed"
        : stale
          ? "Edited since review"
          : status === "done"
            ? issues.length
              ? `${issues.length} issue${issues.length === 1 ? "" : "s"} found`
              : "No issues found"
            : "Ready";
  const statusDot =
    status === "reviewing"
      ? "is-busy"
      : status === "error"
        ? "is-err"
        : stale || issues.length
          ? "is-warn"
          : status === "done"
            ? "is-ok"
            : "";

  const reviewButton = (extraClass = "") => (
    <button
      type="button"
      className={`btn btn-primary ${extraClass}`}
      onClick={runAnalysis}
      disabled={loading || !code.trim()}
      title={!code.trim() ? "Write some Python first" : undefined}
    >
      {loading ? (
        <>
          <span className="spinner" aria-hidden="true" />
          Reading…
        </>
      ) : (
        <>
          Review my code
          <span className="kbd" aria-hidden="true">
            {IS_MAC ? "⌘↵" : "Ctrl ↵"}
          </span>
        </>
      )}
    </button>
  );

  const runButton = (extraClass = "") => (
    <button
      type="button"
      className={`btn btn-ghost btn-run ${extraClass}`}
      onClick={runCode}
      disabled={!code.trim() || termState === "running"}
      title={!code.trim() ? "Write some Python first" : "Run in the terminal without a review"}
    >
      <svg width="10" height="12" viewBox="0 0 10 12" fill="currentColor" aria-hidden="true">
        <path d="M1 1.5v9l8-4.5-8-4.5Z" />
      </svg>
      {termState === "running" ? "Running…" : "Run"}
    </button>
  );

  return (
    <div className="app" data-tab={mobileTab}>
      <a className="skip" href="#editor-region">
        Skip to code editor
      </a>

      <header className="top">
        <a className="brand" href="/" aria-label="acqr home">
          <img src="/logo/mark-on-dark.svg" alt="" className="brand-mark" />
          <span className="wordmark">acqr</span>
          <span className="brand-tag">A Quiet Tutor for Python</span>
        </a>
        <div className="top-actions">
          <a
            className="gh-link"
            href={GITHUB_URL}
            target="_blank"
            rel="noreferrer"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
              <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
            </svg>
            <span>GitHub</span>
          </a>
          <button type="button" className="btn btn-ghost" onClick={reset}>
            Reset
          </button>
          {runButton()}
          {reviewButton()}
        </div>
      </header>

      <nav className="tabs" role="tablist" aria-label="Workspace">
        {[
          ["code", "Code"],
          ["tutor", "Tutor"],
          ["output", "Output"],
        ].map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={mobileTab === id}
            className="tab"
            onClick={() => setMobileTab(id)}
          >
            {label}
            {id === "tutor" && status === "done" && issues.length > 0 && (
              <span className="tab-badge">{issues.length}</span>
            )}
          </button>
        ))}
      </nav>

      <main className="studio">
        <div className="workbench">
          <section className="editor-pane" aria-label="Code editor" id="editor-region">
            <div className="pane-head">
              <span className="pane-title">
                <span className="file-dot" aria-hidden="true" />
                untitled.py
              </span>
              <span className="spacer" />
              <span className="pane-note">Python</span>
            </div>
            <div className="editor-wrap">
              <Editor
                height="100%"
                defaultLanguage="python"
                theme="acqr-dark"
                value={code}
                onChange={(v) => setCode(v ?? "")}
                beforeMount={defineTheme}
                onMount={handleMount}
                loading={<div className="editor-loading">Loading editor…</div>}
                options={{
                  automaticLayout: true,
                  minimap: { enabled: false },
                  fontSize: 13.5,
                  fontFamily:
                    "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
                  fontLigatures: false,
                  lineHeight: 22,
                  padding: { top: 16, bottom: 16 },
                  scrollBeyondLastLine: false,
                  renderLineHighlight: "line",
                  cursorBlinking: "smooth",
                  smoothScrolling: true,
                  tabSize: 4,
                  insertSpaces: true,
                  wordWrap: "off",
                  overviewRulerLanes: 0,
                  hideCursorInOverviewRuler: true,
                  scrollbar: {
                    vertical: "auto",
                    horizontal: "auto",
                    verticalScrollbarSize: 10,
                    horizontalScrollbarSize: 10,
                    useShadows: false,
                  },
                }}
              />
            </div>
          </section>

          <section className="drawer" aria-label="Terminal output">
            <div className="drawer-bar">
              <button
                type="button"
                className="drawer-toggle"
                aria-expanded={consoleOpen}
                aria-controls="terminal-body"
                onClick={() => setConsoleOpen((o) => !o)}
              >
                <svg className="chev" width="12" height="12" viewBox="0 0 12 12" fill="none" aria-hidden="true">
                  <path d="M2.5 7.5 6 4l3.5 3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                Terminal
              </button>
              <span className={`term-state is-${termState}`} aria-live="polite">
                {termState === "running"
                  ? "running"
                  : termState === "exited"
                    ? "exited"
                    : termState === "error"
                      ? "not connected"
                      : "idle"}
              </span>
              {termState === "running" && (
                <span className="drawer-hint">
                  input() works — click the terminal, type, press Enter
                </span>
              )}
            </div>
            <div className="drawer-body" id="terminal-body" hidden={!consoleOpen}>
              {runRequest ? (
                <Suspense fallback={<div className="term-empty">Loading terminal…</div>}>
                  <InteractiveTerminal
                    runRequest={runRequest}
                    onStateChange={setTermState}
                  />
                </Suspense>
              ) : (
                <div className="term-empty">
                  Nothing run yet. Press Run, or review your code and it executes here.
                </div>
              )}
            </div>
          </section>
        </div>

        <aside className="tutor" aria-label="Tutor review">
          <div className="pane-head">
            <span className="tutor-dot" aria-hidden="true" />
            <span className="tutor-name">Tutor</span>
            <span className="spacer" />
            {status === "done" && issues.length > 0 && (
              <span className="pane-note">
                {issues.length} issue{issues.length === 1 ? "" : "s"}
              </span>
            )}
          </div>

          <div className="tutor-scroll">
            <p className="sr-only" aria-live="polite">
              {statusText}
            </p>

            {status === "idle" && (
              <div className="empty">
                <p className="empty-kicker">acqr · tutor</p>
                <h1>Paste a few lines. I will read them with you.</h1>
                <p className="lede">
                  I check the syntax first, then look for the mistakes that
                  bite beginners — a mutable default, append() returning
                  None, that kind of thing — and point at the exact line.
                </p>
                <ol className="steps">
                  <li>Write or paste Python in the editor.</li>
                  <li>
                    Press <strong>Review my code</strong> ({IS_MAC ? "⌘" : "Ctrl"} + Enter).
                  </li>
                  <li>Read the note, jump to the line, apply the fix if it makes sense.</li>
                </ol>
                <div className="examples">
                  <p className="examples-label">Try a broken example</p>
                  <div className="example-chips">
                    {EXAMPLES.map((example) => (
                      <button
                        key={example.label}
                        type="button"
                        className={`chip ${code === example.code ? "is-selected" : ""}`}
                        aria-pressed={code === example.code}
                        onClick={() => loadExample(example)}
                      >
                        {example.label}
                      </button>
                    ))}
                  </div>
                  <p className="examples-note">
                    Run executes your code in the terminal under the editor.
                    Reviewing runs it too, after the tutor has read it.
                  </p>
                </div>
              </div>
            )}

            {loading && (
              <div aria-hidden="true">
                <p className="skeleton-note">
                  <span className="spinner" />
                  Reading your code…
                </p>
                <div className="skel skel-title" />
                <div className="skel skel-line w90" />
                <div className="skel skel-line w80" />
                <div className="skel skel-line w60" />
                <div className="skel skel-card" />
              </div>
            )}

            {status === "error" && (
              <div className="error-card" role="alert">
                <h2>The review didn't go through</h2>
                <p>{reqError}</p>
                <button type="button" className="btn btn-retry" onClick={runAnalysis}>
                  Retry review
                </button>
              </div>
            )}

            {status === "done" && issues.length === 0 && (
              <div className="clean">
                <div className="clean-icon" aria-hidden="true">
                  <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
                    <path d="M3.5 9.5 7 13 14.5 5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </div>
                <h2>
                  {notices.length
                    ? "No issues found by static checks."
                    : "No issues found."}
                </h2>
                <p>
                  {stale
                    ? "You've edited the code since this review — review again to check the new version."
                    : "Nothing flagged. Check the terminal to see what the code printed, then try breaking something on purpose."}
                </p>
                <button
                  type="button"
                  className="btn btn-ghost"
                  onClick={() => {
                    setConsoleOpen(true);
                    setMobileTab("output");
                  }}
                >
                  Show terminal
                </button>
                {notices.map((notice, i) => (
                  <div className="notice" key={i}>
                    <h3>{notice.error}</h3>
                    <p>{notice.explanation}</p>
                    {notice.suggestion && <p>{notice.suggestion}</p>}
                  </div>
                ))}
              </div>
            )}

            {status === "done" && issues.length > 0 && (
              <>
                <div className="summary">
                  <p className="summary-line">
                    {counts.high > 0
                      ? "Start with the high-severity line."
                      : "Worth a look before you move on."}
                    <span className="summary-counts">
                      {[
                        counts.high && `${counts.high} high`,
                        counts.medium && `${counts.medium} medium`,
                        counts.low && `${counts.low} low`,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </span>
                  </p>
                  <div
                    className="tally"
                    role="img"
                    aria-label={`${counts.high} high, ${counts.medium} medium, ${counts.low} low severity issues`}
                  >
                    {issues.map((issue, i) => (
                      <span
                        key={i}
                        className={`t-${severityOf(issue)}`}
                        style={{ flexGrow: 1 }}
                      />
                    ))}
                  </div>
                </div>

                {stale && (
                  <p className="stale-note">
                    <span>
                      <strong>Code changed since this review.</strong> Line
                      numbers below refer to the version you reviewed — review
                      again for a fresh read.
                    </span>
                  </p>
                )}

                <ul className="issue-list">
                  {issues.map((issue, idx) => (
                    <li
                      key={`${issue.issue_key || issue.error}-${idx}`}
                      className={`issue-row ${idx === selectedIdx ? "is-selected" : ""}`}
                    >
                      <button
                        type="button"
                        className="issue-row-main"
                        aria-current={idx === selectedIdx || undefined}
                        onClick={() => selectIssue(idx, false)}
                      >
                        <SeverityPill severity={severityOf(issue)} />
                        <span className="issue-row-title">
                          {issue.error || issue.message || "Issue"}
                        </span>
                      </button>
                      {issue.line >= 1 && (
                        <button
                          type="button"
                          className="line-chip"
                          onClick={() => selectIssue(idx, true)}
                          title="Show this line in the editor"
                        >
                          L{issue.line}
                        </button>
                      )}
                    </li>
                  ))}
                </ul>

                {selected && (
                  <IssueCard
                    key={`${selected.issue_key || selected.error}-${selectedIdx}`}
                    issue={selected}
                    stale={stale}
                    codeLines={(reviewedCode ?? code).split("\n")}
                    applied={applied.has(selected.issue_key || selected.error)}
                    onApplyFix={() => applyFix(selected)}
                    onJumpToLine={jumpToLine}
                  />
                )}

                {notices.map((notice, i) => (
                  <div className="notice" key={i}>
                    <h3>{notice.error}</h3>
                    <p>{notice.explanation}</p>
                  </div>
                ))}
              </>
            )}
          </div>
        </aside>
      </main>

      <footer className="statusbar" aria-label="Status">
        <span className="status-state">
          <span className={`status-dot ${statusDot}`} aria-hidden="true" />
          {statusText}
        </span>
        <span>
          Ln {cursor.line}, Col {cursor.column}
        </span>
        <span>{code.split("\n").length} lines</span>
        <span className="spacer" />
        <span>Python</span>
        <span
          className={`status-api ${apiState === "ok" ? "is-ok" : apiState === "down" ? "is-down" : ""}`}
          title={
            apiState === "unknown"
              ? "Checking the tutor service…"
              : apiState === "ok"
                ? "Tutor service reachable"
                : "Tutor service unreachable"
          }
        >
          API{" "}
          {apiState === "ok"
            ? "reachable"
            : apiState === "down"
              ? "unreachable"
              : "checking…"}
        </span>
      </footer>

      <div className="mobile-cta">
        <button type="button" className="btn btn-ghost" onClick={reset}>
          Reset
        </button>
        {runButton()}
        {reviewButton()}
      </div>
    </div>
  );
}
