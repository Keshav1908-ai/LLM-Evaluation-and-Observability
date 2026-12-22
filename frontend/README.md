# LLMInsight web app

This is the LLMInsight UI, built with Next.js (App Router), React 19, TypeScript, Tailwind v4, Radix primitives, TanStack Query and Table, Recharts and Monaco.

The browser only talks to this server. Requests to `/api/*` are proxied to the FastAPI backend (`BACKEND_URL`), so the session cookie stays first-party, and CSRF uses a double-submit header.

## Run

```bash
npm install          # also copies Monaco into public/monaco (served from this origin, no CDN)
npm run dev          # http://127.0.0.1:3000, expects the API on BACKEND_URL (default http://127.0.0.1:8000)
```

Or start the API and the web app together from the repository root with `./scripts/dev.sh` (or `.\scripts\dev.ps1`).

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` / `build` / `start` | Next.js development server, production build, production server |
| `npm run lint` · `npm run typecheck` | ESLint and `tsc --noEmit` |
| `npm test` | Vitest and Testing Library unit tests |
| `npm run e2e` | Playwright end-to-end tests. They need a running API and web app, or `E2E_START_SERVERS=1`; see `.env.example`. |
| `npm run gen:api` | Regenerate `src/lib/api/schema.d.ts` from the running API's OpenAPI document |

## Layout

```
src/app/(auth)/       login, register, forgot / reset password, onboarding
src/app/(app)/        authenticated pages: overview, traces, prompts, datasets, evaluations,
                      experiments, compare, analytics, alerts, settings
src/components/       design-system primitives (ui/), app shell, charts, waterfall, data table, settings panels
src/lib/api/          typed fetch client (CSRF, project header, error envelope) + generated OpenAPI types
src/lib/              formatting, validation (zod), workspace context, utilities
e2e/                  Playwright specs
```

API types come from the backend's OpenAPI schema (`src/lib/api/schema.d.ts`). After changing a backend schema, run `npm run gen:api` and fix the type errors it reveals.
