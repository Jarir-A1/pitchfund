# PitchFund web app (Angular)

The pages people see and click. Angular 22 with standalone components and signals,
TypeScript, Tailwind CSS 4, TanStack Query for server data and the Angular CDK for dialogs
and menus. The browser only talks to this app's own address: every `/api/*` request is
forwarded to the FastAPI backend, so the session cookie is first-party and the live funding
stream (Server-Sent Events) works through the same origin.

## Run it on your computer

The backend must be running on http://localhost:8000 first (see `scripts/dev-backend.ps1`).

```bash
npm install
npm run dev          # http://localhost:3000, /api is forwarded to :8000 (proxy.conf.json)
```

## Checks

```bash
npm run typecheck    # TypeScript, strict
npm run build        # production build into dist/pitchfund-web/browser
npm run gen:api      # refresh src/app/core/api-types.ts from the running backend (after API changes)
```

## Where things are

```
src/app/core/       API client, auth, theme, toasts, live events, query hooks (core/queries)
src/app/ui/         design system: button, card, badge, field, dialog, menu, data, feedback ...
src/app/shell/      signed-in layout: sidebar, top bar, breadcrumbs, account menu
src/app/pages/      one file per route (auth, profile, admin, lecturer, participant)
src/app/features/   bigger parts used by the pages (campaign tabs, judging, evaluation, room)
src/styles.css      design tokens for light and dark mode
```

## Deploying

* **Docker:** `Dockerfile` builds the app and serves it with Caddy on port 3000 (`Caddyfile`).
  Set `BACKEND_INTERNAL_URL` on the container (default `http://backend:8000`).
* **Vercel:** set the Root Directory to `frontend` and add `BACKEND_INTERNAL_URL` (your Render
  address). `vercel.json` runs `npm run vercel-build`, which writes the routing rules with
  `tools/vercel-output.mjs`. Vercel reads the variable only while it builds, so redeploy after
  changing it.
