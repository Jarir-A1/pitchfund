# PitchFund web app (Angular)

The pages people see and click. Angular 22 with standalone components and signals,
TypeScript, Tailwind CSS 4, TanStack Query for server data and the Angular CDK for dialogs
and menus. The look is an Apple-style **Liquid Glass** design system (`src/styles.css`): glass
on the navigation layer (sidebar, top bar, tabs, menus, dialogs, toasts, main buttons), solid and
readable content, light and dark themes, and fallbacks for reduced motion, reduced transparency,
high contrast and print.

The browser only talks to this app's own address: every `/api/*` request is forwarded to the
Flask backend, so the session cookie is first-party. Live campaign updates use a tiny "pulse"
check every few seconds while a tab is visible (`src/app/core/events.ts`), which works the same on
a server and on AWS Lambda.

## Run it on your computer

The backend must be running on http://localhost:8000 first (`scripts/dev-backend.ps1`).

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
src/app/core/       API client, auth, theme, toasts, live updates (pulse), query hooks (core/queries)
src/app/ui/         design system: button, card, badge, field, dialog, menu, data, feedback,
                    indicator (sliding glass pill), count-up numbers
src/app/shell/      signed-in layout: glass sidebar, top bar, breadcrumbs, account menu
src/app/pages/      one file per route (auth, profile, admin, lecturer, participant)
src/app/features/   bigger parts used by the pages (campaign tabs, judging, evaluation, room)
src/styles.css      design tokens and glass materials for light and dark mode
```

## Deploying

`Dockerfile` builds the app and serves it with Caddy on port 3000 (`Caddyfile`). Set
`BACKEND_INTERNAL_URL` on the container (default `http://backend:8000`). Behind AWS CloudFront
also set `TRUSTED_PROXIES` and `ORIGIN_VERIFY` (the AWS deploy script does this).
