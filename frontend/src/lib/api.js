// Where the frontend finds the backend.
//
// - VITE_API_URL set at build time: use that backend (REST + WebSocket
//   terminal with interactive input()).
// - Local dev (vite): the uvicorn backend on localhost:8000.
// - Production build with nothing set: same-origin /api, served by the
//   Vercel serverless function in api/index.py. Serverless has no
//   WebSocket terminal, so Run uses the HTTP endpoint there.
const configured = import.meta.env.VITE_API_URL;

export const API_BASE_URL =
  configured || (import.meta.env.DEV ? "http://localhost:8000" : "/api");

// True when Run must go over HTTP POST /run-code instead of the
// WebSocket terminal (deployed serverless mode).
export const USE_HTTP_RUN = !configured && !import.meta.env.DEV;

export const WS_URL = API_BASE_URL.replace(/^http/, "ws") + "/ws/run-code";
