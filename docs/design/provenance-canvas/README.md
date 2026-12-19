# Phase B frontend design: Provenance Canvas

A visual design for the Phase B web client (React 19, TypeScript 5.9 strict, Vite 8, React Router 8,
TanStack Query 5, Zustand 5, openapi-fetch, Tailwind 4, TanStack Table 9 + Virtual, ECharts 6,
React Flow). It is a design only: no React code yet. All data on the screens is made-up sample data.

## Files
- `Main.dc.html`: Ask screen. Provenance ribbon (code vs LLM steps), lens panel (how made), clarify fork, per-card verdict.
- `Architecture.dc.html`: frontend layers mapped to the stack (contract, server state, client state, features, shell).
- `Replay.dc.html`: offline replay gate (v7 to v8), regressions, override with required reason; actor is the OS user, not typed.
- `canvas.json`: canvas layout.

These are Claude Design canvas files (`.dc.html`). They open in the Claude canvas; they need its `support.js` runtime,
which is not stored here, so they do not render in a plain browser.

## Principles
- The server is the only author of numbers, charts and SQL text. The browser renders a `TurnResponse`.
- Errors are fixed API codes mapped to one plain sentence each. No server text is shown.
- The signed token lives in memory only. Logs show endpoint and status, never question text or tokens.
