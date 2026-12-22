# LLMInsight — LLM evaluation and observability

LLMInsight is a self-hosted platform for teams building LLM applications. It lets you see what your app does in production and measure whether a change made it better or worse.

- **Trace** every request: nested spans for LLM calls, retrieval, tools and agent steps, with prompts, outputs, tokens, cost, latency, time to first token and errors.
- **Evaluate** prompts and models against versioned datasets. There are 21 built-in metrics (reference-based, RAG, retrieval ranking, structure, safety, latency), plus LLM-as-judge and your own Python evaluators. Regressions are detected against a baseline run.
- **Monitor** latency percentiles, error rates, token usage and estimated cost over any window. Alert rules deliver in-app, by webhook or by email.
- **Manage prompts** with immutable versions, diffs, a single active version and a streaming playground for every connected provider.

It runs with **no Docker and no paid API keys**: the API uses SQLite and in-process jobs, and a deterministic mock provider stands in for real models. Mock runs are labelled *simulated* everywhere. Point it at PostgreSQL and Redis when you need production-like infrastructure.

## Quick start

You need Python 3.12+ and Node.js 20+.

```bash
./scripts/dev.sh          # macOS / Linux / Git Bash
.\scripts\dev.ps1         # Windows PowerShell (-Reseed to rebuild demo data)
```

The first run creates `backend/.venv`, installs everything and seeds a synthetic demo workspace. Then open:

- Web app: http://127.0.0.1:3000. Sign in as `demo@llminsight.dev` with password `Demo-Password-2026!`
- API docs (OpenAPI): http://127.0.0.1:8000/docs

To rebuild the demo data, run `./scripts/dev.sh --reseed`.

<details>
<summary>Manual setup</summary>

```bash
# API
cd backend
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]" -e "../llminsight-sdk[dev]"
cp .env.example .env
python -m app.seed                                # optional demo data
uvicorn app.main:app --port 8000 --reload

# Web app (second terminal)
cd frontend
npm install
npm run dev
```
</details>

### Production-like infrastructure

```bash
docker compose up -d       # PostgreSQL 16 + Redis 7, bound to 127.0.0.1
```

Then in `backend/.env`:

```
DATABASE_URL=postgresql+asyncpg://llminsight:llminsight@localhost:5432/llminsight
REDIS_URL=redis://localhost:6379/0
JOB_BACKEND=arq
```

Run `alembic upgrade head`, start the API, and start a worker with `arq app.jobs.worker.WorkerSettings`.

## Send traces

Create an API key with the `ingest` scope in **Settings → API keys**. Then pick one of these clients.

**Python SDK** ([llminsight-sdk/](llminsight-sdk/README.md)):

```python
import llminsight
from openai import OpenAI
from llminsight.integrations.openai import instrument_openai

llminsight.init(environment="development")   # LLMINSIGHT_API_KEY, LLMINSIGHT_HOST
client = instrument_openai(OpenAI())

@llminsight.observe(type="agent")
def answer(question: str) -> str:
    return client.chat.completions.create(model="gpt-4o-mini", messages=[{"role": "user", "content": question}]).choices[0].message.content
```

**TypeScript / Node.js SDK** ([llminsight-sdk-js/](llminsight-sdk-js/README.md)):

```ts
import * as llminsight from "llminsight";
import OpenAI from "openai";

llminsight.init({ environment: "development" });
const openai = llminsight.wrapOpenAI(new OpenAI());
const answer = llminsight.observe(async (q: string) => openai.chat.completions.create({ model: "gpt-4o-mini", messages: [{ role: "user", content: q }] }), { type: "agent" });
```

**Any OpenTelemetry exporter.** The OTLP/HTTP endpoint accepts protobuf or JSON, gzip optional, and maps the GenAI semantic conventions:

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/api/v1/otel/v1/traces
OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer lli_..."
```

**Plain REST:** `POST /api/v1/traces` or `/api/v1/traces/batch`. See [docs/API_SPECIFICATION.md](docs/API_SPECIFICATION.md).

## Repository layout

| Path | What it is |
|---|---|
| [backend/](backend/) | FastAPI modular monolith: SQLAlchemy 2 (async), Alembic, ARQ or in-process jobs, provider adapters, evaluation engine |
| [frontend/](frontend/) | Next.js App Router, TypeScript, Tailwind, TanStack Query, Recharts, Monaco |
| [llminsight-sdk/](llminsight-sdk/) | Python SDK: `@observe`, OpenAI / Anthropic / LangChain / FastAPI integrations |
| [llminsight-sdk-js/](llminsight-sdk-js/) | TypeScript SDK for Node.js 18+: `observe`, OpenAI / Anthropic wrappers |
| [benchmarks/](benchmarks/) | Measured API and SDK benchmarks, with the scripts that produced them |
| [docs/](docs/) | Architecture, API, database, security and roadmap |

## Configuration

All backend settings are environment variables, documented in [backend/.env.example](backend/.env.example). The most important ones:

| Setting | Default | Notes |
|---|---|---|
| `DATABASE_URL` | SQLite file | `postgresql+asyncpg://…` for production |
| `REDIS_URL`, `JOB_BACKEND` | unset, `inline` | `arq` with Redis runs jobs in a separate worker |
| `SECRET_KEY`, `ENCRYPTION_KEY` | dev placeholders | Required in production (Fernet key for provider credentials) |
| `MAIL_BACKEND` | `console` | `smtp` (with `SMTP_HOST`, …) sends invitations, reset links and email alerts. `disabled` sends nothing. |
| `PUBLIC_APP_URL` | `http://localhost:3000` | Used for links in emails |
| `NOTIFICATION_RETENTION_DAYS`, `AUDIT_LOG_RETENTION_DAYS` | 90, 365 | 0 keeps forever. Trace and evaluation retention are set per project in Settings. |

With `ENVIRONMENT=production`, the server refuses to start with insecure settings (development secrets, insecure cookies, exposed reset tokens, a console mailer). See [docs/SECURITY.md](docs/SECURITY.md).

## Tests

```bash
cd backend && pytest -q                       # API: 98 tests (SQLite; set TEST_DATABASE_URL for PostgreSQL)
cd llminsight-sdk && pytest -q -m "not live"  # Python SDK
cd llminsight-sdk-js && npm test              # TypeScript SDK
cd frontend && npm test && npm run e2e        # Vitest unit tests, Playwright end-to-end
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs:

- lint and type checks
- every suite above, the backend on both SQLite and PostgreSQL
- the SDK suites on several Python and Node versions
- a migration round-trip
- an end-to-end job: a production build of the web app, plus both SDKs' live tests against a running API

## Documentation

- [Architecture](docs/ARCHITECTURE.md): components, request lifecycle, tracing pipeline, evaluation engine, jobs
- [API specification](docs/API_SPECIFICATION.md): authentication, errors, ingestion, evaluations, alerts, full endpoint list
- [Database design](docs/DATABASE_DESIGN.md): schema, indexes, migrations, retention
- [Security](docs/SECURITY.md): auth, tenant isolation, secrets, redaction, limits, known limitations
- [Development roadmap](docs/DEVELOPMENT_ROADMAP.md): what each phase delivered and what comes next
- [Benchmarks](benchmarks/README.md): measured throughput and latency, and how to reproduce them
