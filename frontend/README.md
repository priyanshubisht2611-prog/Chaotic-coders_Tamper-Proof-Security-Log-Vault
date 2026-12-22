# Sentinel Vault - Frontend

React dashboard for the Sentinel Vault tamper-evident security log vault.

The backend cuts security logs into time windows. Each window is sealed with a
SHA-256 hash that also covers the previous window's hash, so the windows form a
chain, and the sealed hashes are anchored on a blockchain in Merkle batches.
This dashboard shows what the backend reports for every window (see
`../docs/API.md`, the contract between frontend and backend):

| Status | Meaning |
|---|---|
| `INTACT` | recomputed hash equals the on-chain anchor (never without an anchor) |
| `TAMPERED` | recomputed hash differs from the anchor (or, not anchored yet, from the local seal), or the seal differs from the anchor |
| `MISSING` | anchored on-chain, but the local record or its log lines are gone |
| `PENDING_ANCHOR` | matches its local seal, not anchored on-chain yet (or the chain is offline) |

The window length comes from the backend (`window_seconds`; 1 hour by default,
`SENTINEL_WINDOW_SECONDS=30` for quick demos). The number of windows is whatever
the backend has sealed.

## Live mode and demo data

On start-up the app calls `GET /api/status`.

- **Live backend**: everything shown comes from the API. After any action the
  app re-reads `/api/status` instead of changing windows in the browser.
- **Demo data**: only if no backend answers at all (network error, or a reply
  that is not JSON, such as the empty 500 the Vite dev proxy returns while
  Flask is stopped) the app uses sample data in the browser
  (`src/data/mockLogs.ts`), clearly labelled "Demo data". Its hashes are a real
  v2 hash chain made by `scripts/generate_mock_chain.py` with
  `backend/vault_hash.py`. The "Demo data · retry" chip tries to connect again.
- **Backend errors are never hidden**: if the backend answers `/api/status`
  with an error (500, 401/403, or a window status the app does not know), the
  app stays in live mode and shows "Could not load window status" with the
  backend's message and a Retry button. It does not swap in healthy-looking
  demo windows.

## Signing in (API keys)

No API key is built into the app. Reading `/api/status` is public; everything
else needs a key from an admin (`python backend/manage_keys.py add <name> <role>`).

Click **Sign in** in the control bar and paste the key. The app checks it with
`GET /api/session`, shows the principal and role, keeps the key in
`sessionStorage` (this tab only) and sends it in the `X-API-Key` header.
**Sign out** forgets it.

| Role | Can do in the dashboard |
|---|---|
| viewer | threat detections, audit trail, approvals list, AI investigation |
| operator | + simulate attack (backend needs `SENTINEL_DEMO_MODE=1`), request reset, cloud sync, register push device, push risk summary |
| admin | + approve or reject requests made by someone else |

**Reset in live mode** is dual custody: "Request Reset" (or R) first opens a
confirmation dialog, because the request is recorded on the server. Confirming
files a `reset_demo` request; a different admin approves it in the
**Approvals** panel and the backend archives the data folder (evidence is
never deleted). With demo data, Reset restores the sample data at once. There is no
"delete window" in live mode; "Simulate Deletion" exists only for demo data.

## Panels

- **Window grid, timeline and details**: status, backend reason, time range,
  sealed / recomputed / anchored hashes, Merkle batch, link to the previous
  window's hash.
- **AI investigation** (in the details panel): `GET /api/ai-investigate?window_id=N`;
  shows whether a local LLM or the rule-based explainer answered.
- **Threat detections**: user risk scores and brute force / password spray /
  credential stuffing alerts from `GET /api/user-scores`.
- **Approvals**: pending dual-custody requests, approve / reject.
- **Audit trail**: latest actions from `GET /api/audit` and the result of
  `GET /api/audit/verify` (is the audit log's own hash chain unbroken?).
- **Alerts & siren**: browser push via Firebase (optional) and a siren. The
  panel shows `GET /api/fcm-status` (is push configured on the server, how many
  devices are registered). Operators can **Push Risks**: `POST /api/risk-alerts`
  sends one push summarising new high-risk users and login-attack detections.
  A test alert or risk summary is reported as sent only when the backend says
  at least one device received it.
- **Export JSON**: downloads an *unsigned* snapshot of what the dashboard shows.
  It is a convenience, not proof; re-verify against the hash chain and the chain.

## Accessibility

- Dialogs trap focus, close on Escape and return focus to the button that opened them.
- Single-key shortcuts (V verify, A attack, D demo deletion, R reset, E export,
  S cloud sync, C copy hash, arrows to move, Shift+R full reset) are ignored
  while typing or in a dialog, and can be switched off with **Shortcuts on/off**.
  A and live-mode R open a confirmation dialog first. The only shortcut that
  changes anything on the server directly is S (cloud sync uploads sealed
  windows; nothing is deleted).
- The siren never plays on its own until you turn **Sound on**; **Muted** stops it.
- `prefers-reduced-motion` turns off the heavy animations.

## Setup

Requires **Node 24.12 or newer** (`engines` in `package.json`). The firebase 13
SDK in `package-lock.json` declares `node >=24.12.0` (and its OpenTelemetry
dependencies `>=22.15.0`); on older Node, `npm ci` warns with EBADENGINE, or
fails if `engine-strict` is set. If you must stay on Node 20/22, the
alternative is firebase 12.x, which supports Node 20 (change `package.json`
and regenerate the lock file).

```bash
cd frontend
npm ci              # exact versions from package-lock.json
npm run dev         # http://127.0.0.1:3000, /api/* is proxied to Flask on http://127.0.0.1:5000
```

The dev server listens on 127.0.0.1 only (`server.host` in `vite.config.ts`),
because it proxies every `/api` route to Flask. To open the dashboard from another
machine on purpose, run `npm run dev -- --host` (all interfaces) or
`npm run dev -- --host <LAN address>`; anyone who can reach port 3000 can then
reach the API through the proxy too, so only do this on a network you trust and
with API keys configured.

Start the backend in a second shell (see the root README) and reload the page
for live mode. Without it the app runs on demo data.

### Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Vite dev server on http://127.0.0.1:3000 (`-- --host` to listen on the network) |
| `npm run build` | type check (`tsc -b`) and production build into `dist/` (emptied first); Flask serves `dist/` |
| `npm run lint` | ESLint, zero warnings allowed |
| `npm test` | Vitest: 134 tests in 23 files (store, API client and repository with mocked `fetch`, components in jsdom, Vite config) |
| `npm run format` | Prettier |

### Environment variables (optional)

Copy `.env.example` to `.env.local` (git-ignored). All variables are for
Firebase push notifications only: `VITE_FIREBASE_API_KEY`,
`VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`,
`VITE_FIREBASE_STORAGE_BUCKET`, `VITE_FIREBASE_MESSAGING_SENDER_ID`,
`VITE_FIREBASE_APP_ID`, `VITE_FIREBASE_VAPID_KEY`. Without them push is off and
the panel says so. `VITE_*` values end up in the public bundle, so never put a
backend API key there.

The service worker (`public/firebase-messaging-sw.js`) gets the Firebase config
and the installed firebase SDK version injected by `tooling/swConfig.ts` at
dev-serve and build time.

## Directory layout

```
frontend/
├── public/                  favicon.svg/.ico, icon-192.png, firebase-messaging-sw.js, videos/
├── scripts/                 generate_mock_chain.py (demo hashes), make_icons.py
├── tooling/swConfig.ts      service worker placeholder injection (used by vite.config.ts)
└── src/
    ├── app/                 App, ErrorBoundary
    ├── data/mockLogs.ts     demo data (used only when the backend is unreachable)
    ├── features/
    │   ├── approvals/       dual-custody Approvals panel
    │   ├── attack/          attack cinematic and its state machine
    │   ├── audit/           Audit trail panel
    │   ├── auth/            Sign-in dialog
    │   ├── hero/            landing section
    │   ├── investigation/   AI investigation panel
    │   ├── notifications/   push notifications and siren
    │   ├── timeline/        counters, time axis, window grid and details
    │   └── verification/    control bar, scan beam, event feed, threat detections
    ├── services/
    │   ├── apiClient.ts         typed fetch wrapper for docs/API.md
    │   ├── apiLogRepository.ts  live repository (maps /api/status)
    │   ├── mockLogRepository.ts demo repository
    │   ├── logRepository.ts     the interface both implement
    │   ├── session.ts           API key storage and roles
    │   ├── preferences.ts       shortcut and sound settings
    │   ├── firebase.ts, alarm.ts
    ├── shared/              Dialog, focus trap, shortcut guard, UI atoms
    ├── store/useVaultStore.ts   Zustand store
    ├── test/                fake backend and store helpers for tests
    └── types/log.ts
```

## Stack

React 18, TypeScript 5, Vite 5, Tailwind CSS 3, Framer Motion 11, Zustand 4,
Lucide icons, Firebase 13 (optional push), Vitest 2 + Testing Library + jsdom.
