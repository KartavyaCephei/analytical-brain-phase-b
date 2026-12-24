# Cephei questions: the browser part

- `npm install`, then `npm run dev:mocks`: all screens with a mock server, no backend. "Explore" lists the 21 case screens and the pages of later steps.
- `npm run dev`: the same with the real server on port 8000.
- Checks: `npm run typecheck`, `npm run lint`, `npm test`, `npm run build`, `npm run test:e2e` (phone and desktop, light and dark, no sideways scroll; pictures go to `test-results/shots/`). With an installed browser: `PW_CHANNEL=msedge` (PowerShell: `$env:PW_CHANNEL="msedge"`).
- `npm run api:types` makes `src/api/schema.d.ts` from `../docs/contracts/ui-openapi.json`. Never edit it by hand.

## Where things are
- `src/features/questions/<area>/`: shell, ask, answer, charts, states, progress, evidence, history, saved, boards, watch, home.
- `src/mocks/`: the only place for sample data. Add your handlers to `handlers.ts`, your preview page to `pages.tsx`.
- `src/styles/theme.css`: the only place for colours, light and dark.

## Open and closed parts (`shell/features.ts`)
- Progress (step 13) is open for everybody.
- Evidence (step 12) and conversations (step 14) are open for everybody. `false` in `features` hides them.
- Charts (step 18) and the watchlist (step 16) are open for everybody.
- Saved views (step 15), dashboards (step 16) and Home (step 17) are connected, but open only in `npm run dev` and `dev:mocks`: a run of a view (`POST /views/{id}/run`) has no display texts yet (`text`, `axis_ticks`, `share_text`). When the server sends them, set `views`, `boards` and `home` to `true`.
- Pages: `#home`, `#boards`, `#board/<id>`, `#watch` (in the menu only while Home is closed).
- `src/api/later.ts` has the one type that the server does not have yet: `options.areas` of `GET /boards`.

## Rules that `src/test/guards.test.ts` checks
- The browser shows the text of the server. It never calculates or formats a business number.
- No sample name, currency sign or `toLocaleString` outside mocks and tests. No literal colour outside `theme.css`.
- No name of a hidden feature (D-5) on a screen.
