import { useEffect, useRef } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";

import { API_BASE_URL, USE_HTTP_RUN, WS_URL } from "../lib/api";

// Runs a snippet and shows output in the terminal drawer. Two modes:
// - WebSocket (local/Docker or VITE_API_URL backend): streams merged
//   stdout/stderr, accepts stdin lines (so input() works), ends with a
//   "[Process exited]" line.
// - HTTP (deployed serverless demo): one POST /run-code, output printed
//   when it returns, no stdin — input() gets a clear note instead.
// `runRequest` is a { id, code } snapshot so edits made while a program
// runs don't change what's executing.
export default function InteractiveTerminal({ runRequest, onStateChange }) {
  const hostRef = useRef(null);
  const termRef = useRef(null);
  const wsRef = useRef(null);
  const stateCbRef = useRef(onStateChange);
  useEffect(() => {
    stateCbRef.current = onStateChange;
  }, [onStateChange]);

  // Create the terminal once; keep it fitted to its container (drawer
  // open/close, mobile tab switches, window resizes).
  useEffect(() => {
    if (!hostRef.current) return undefined;

    const term = new Terminal({
      theme: {
        background: "#0a0c10",
        foreground: "#c9d1d9",
        cursor: "#e6eaf2",
        selectionBackground: "rgba(34, 211, 238, 0.28)",
        black: "#1e242e",
        red: "#f87171",
        green: "#34d399",
        yellow: "#fbbf24",
        blue: "#7dd3fc",
        magenta: "#a78bfa",
        cyan: "#22d3ee",
        white: "#e6eaf2",
        brightBlack: "#7c8594",
        brightRed: "#fca5a5",
        brightGreen: "#6ee7b7",
        brightYellow: "#fcd34d",
        brightBlue: "#bae6fd",
        brightMagenta: "#c4b5fd",
        brightCyan: "#67e8f9",
        brightWhite: "#ffffff",
      },
      fontFamily: "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, monospace",
      fontSize: 13,
      lineHeight: 1.45,
      cursorBlink: true,
      disableStdin: true,
      scrollback: 2000,
    });
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    term.open(hostRef.current);
    termRef.current = term;

    const fit = () => {
      const el = hostRef.current;
      if (el && el.clientWidth > 0 && el.clientHeight > 0) {
        try {
          fitAddon.fit();
        } catch {
          /* container mid-layout; next resize will fit */
        }
      }
    };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(hostRef.current);

    return () => {
      observer.disconnect();
      wsRef.current?.close();
      term.dispose();
      termRef.current = null;
    };
  }, []);

  // Start a run whenever a new run snapshot arrives (Run button or review).
  useEffect(() => {
    if (!runRequest) return undefined;
    const term = termRef.current;
    if (!term) return undefined;

    let settled = false;
    const settle = (state) => {
      if (settled) return;
      settled = true;
      term.options.disableStdin = true;
      stateCbRef.current?.(state);
    };
    const write = (text) =>
      term.write(String(text).replace(/\r?\n/g, "\r\n"));

    term.clear();
    term.reset();
    stateCbRef.current?.("running");

    if (USE_HTTP_RUN) {
      const controller = new AbortController();
      fetch(`${API_BASE_URL}/run-code`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: runRequest.code }),
        signal: controller.signal,
      })
        .then(async (res) => {
          if (!res.ok) throw new Error(`http-${res.status}`);
          return res.json();
        })
        .then((data) => {
          if (data.stdout) write(data.stdout);
          if (data.stderr) write(`\x1b[31m${data.stderr}\x1b[0m`);
          if (data.note) write(`\n\x1b[33m${data.note}\x1b[0m\n`);
          const label = data.timed_out
            ? "[Process stopped: time limit]"
            : `[Process exited${data.exit_code ? ` with code ${data.exit_code}` : ""}]`;
          write(`\n\x1b[2m${label}\x1b[0m\r\n`);
          settle("exited");
        })
        .catch((err) => {
          if (controller.signal.aborted) return;
          console.error("acqr runner request failed:", err);
          write(
            "\r\n\x1b[31mCouldn't reach the runner. Check your connection and press Run again.\x1b[0m\r\n",
          );
          settle("error");
        });
      return () => controller.abort();
    }

    const ws = new WebSocket(WS_URL);
    wsRef.current = ws;

    ws.onopen = () => {
      term.options.disableStdin = false;
      ws.send(runRequest.code);
    };

    ws.onmessage = (event) => {
      const text = String(event.data)
        .replace(/\r?\n/g, "\r\n")
        .replace("[Process exited]", "\x1b[2m[Process exited]\x1b[0m");
      term.write(text);
      if (String(event.data).includes("[Process exited]")) settle("exited");
    };

    ws.onerror = () => {
      console.error("acqr runner connection failed");
      term.write(
        "\r\n\x1b[31mCouldn't connect to the runner. Check your connection and press Run again.\x1b[0m\r\n",
      );
      settle("error");
    };

    ws.onclose = () => settle("exited");

    // Local echo + line buffering: the backend process has no PTY, so input
    // is sent a line at a time on Enter (enough for input()).
    let inputBuffer = "";
    const onData = term.onData((data) => {
      if (ws.readyState !== WebSocket.OPEN || settled) return;
      if (data === "\r") {
        term.write("\r\n");
        ws.send(inputBuffer + "\n");
        inputBuffer = "";
      } else if (data === "\x7f") {
        if (inputBuffer.length > 0) {
          inputBuffer = inputBuffer.slice(0, -1);
          term.write("\b \b");
        }
      } else if (data >= " ") {
        term.write(data);
        inputBuffer += data;
      }
    });

    return () => {
      onData.dispose();
      ws.close();
    };
  }, [runRequest]);

  return (
    <div className="term-host">
      <div ref={hostRef} style={{ height: "100%" }} />
    </div>
  );
}
