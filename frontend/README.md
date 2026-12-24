# Cephei questions: the browser part

- `npm install`, then `npm run dev:mocks`: all screens with a mock server, no backend. "Explore" lists the 21 case screens and the pages of later steps.
- `npm run dev`: the same with the real server on port 8000.
- Checks: `npm run typecheck`, `npm run lint`, `npm test`, `npm run build`, `npm run test:e2e` (phone and desktop, light and dark, no sideways scroll; pictures go to `test-results/shots/`). With an installed browser: `PW_CHANNEL=msedge` (PowerShell: `$env:PW_CHANNEL="msedge"`).
- `npm run api:types` makes `src/api/schema.d.ts` from `../docs/contracts/ui-openapi.json`. Never edit it by hand.

## Where things are
- `src/features/questions/<area>/`: shell, ask, answer, charts, states, progress, evidence, history, saved, boards, watch, home.
- `src/mocks/`: the only place for sample data. Add your handlers to `handlers.ts`, your preview page to `pages.tsx`.
- `src/styles/theme.css`: the only place for colours, light and dark.

## Empty places to fill (SEAM-F)
- `history/SaveButton`, `history/HistoryRail` (step 14); `saved/SortedTable`, `saved/ExtraBlocks` (step 15); `boards/PinButton`, `watch/HomeWatch` (step 16); `progress/Progress` lines (step 13); `evidence/EvidenceSheet`.
- Home, dashboards, watchlist, conversations: the look is there, with data from props. They are open only in `npm run dev` and `dev:mocks` (`shell/features.ts`).

## Rules that `src/test/guards.test.ts` checks
- The browser shows the text of the server. It never calculates or formats a business number.
- No sample name, currency sign or `toLocaleString` outside mocks and tests. No literal colour outside `theme.css`.
- No name of a hidden feature (D-5) on a screen.
