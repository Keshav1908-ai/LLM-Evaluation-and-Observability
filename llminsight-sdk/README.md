# llminsight-sdk

Python SDK for [LLMInsight](../README.md): trace LLM applications — nested spans, prompts and responses,
token usage, latency, time-to-first-token, errors — and send them to an LLMInsight server **without blocking
or breaking your application**.

- `@observe` decorator for sync, async, generator and async-generator functions
- `with llminsight.trace(...)` / `with llminsight.span(...)` context managers (sync and `async with`)
- Automatic instrumentation for **OpenAI** (and OpenAI-compatible servers: Ollama, vLLM, LM Studio), **Anthropic**,
  **LangChain/LangGraph** (callback handler) and **FastAPI/ASGI** (middleware, W3C `traceparent` propagation)
- Background delivery: batching, retries with backoff, bounded buffer, optional on-disk spool, flush on exit
- Deterministic per-trace sampling, content capture switch, pluggable redaction hook
- Only dependency: `httpx`

## Install

```bash
pip install -e ./llminsight-sdk            # from this repository
pip install -e "./llminsight-sdk[openai]"  # + OpenAI SDK, likewise [anthropic], [langchain], [fastapi]
```

## Configure

Create a project API key in **Settings → API keys** (scope `ingest`), then either pass options to `init` or set
environment variables:

| Option | Env var | Default |
| --- | --- | --- |
| `api_key` | `LLMINSIGHT_API_KEY` | — (without a key the SDK is a no-op) |
| `host` | `LLMINSIGHT_HOST` | `http://127.0.0.1:8000` |
| `environment` | `LLMINSIGHT_ENVIRONMENT` | `production` |
| `release` | `LLMINSIGHT_RELEASE` | — (stored as trace metadata) |
| `enabled` | `LLMINSIGHT_ENABLED` | `true` |
| `sample_rate` | `LLMINSIGHT_SAMPLE_RATE` | `1.0` |
| `capture_content` | — | `True` (set `False` to send no inputs/outputs at all) |
| `redact` | — | `None` (callable applied to every input/output/metadata value) |
| `flush_at` / `flush_interval` | — | 50 traces / 1.0 s |
| `max_queue_size` | — | 10 000 traces (oldest dropped when full) |
| `max_retries` / `timeout` | — | 5 / 10 s |
| `spool_dir` | — | — (persist undeliverable batches, resend on next start) |

```python
import llminsight

llminsight.init(api_key="lli_...", host="http://127.0.0.1:8000", environment="development")
```

## Trace your code

```python
import llminsight
from llminsight import observe

@observe(type="retrieval")
def retrieve(query: str) -> list[str]:
    return search_index(query)

@observe(type="llm", name="generate")
def generate(question: str, docs: list[str]) -> str:
    span = llminsight.current_span()
    span.set_model("gpt-4o-mini", provider="openai")
    answer, usage = call_model(question, docs)
    span.set_usage(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens)
    return answer

@observe(type="agent")
def answer(question: str, user_id: str) -> str:
    llminsight.update_current_trace(user_id=user_id, session_id="s-123", tags=["support"])
    return generate(question, retrieve(question))
```

Each top-level call becomes a trace; nested calls become child spans. The server computes duration,
self-time, cost (from versioned model pricing) and rolls everything up per trace.

Manual spans work the same way, including from async code:

```python
async with llminsight.trace("checkout-assistant", user_id="u-42") as root:
    async with llminsight.span("plan", type="agent"):
        ...
    with root.span("lookup-order", type="tool") as tool:   # explicit parent, no context needed
        tool.set_output(order)
```

## Integrations

```python
# OpenAI (sync/async, streaming with TTFT and usage)
from openai import OpenAI
from llminsight.integrations.openai import instrument_openai
client = instrument_openai(OpenAI())

# Ollama through its OpenAI-compatible endpoint
ollama = instrument_openai(OpenAI(base_url="http://localhost:11434/v1", api_key="ollama"), provider="ollama")

# Anthropic (sync/async, streaming)
from anthropic import Anthropic
from llminsight.integrations.anthropic import instrument_anthropic
claude = instrument_anthropic(Anthropic())

# LangChain / LangGraph
from llminsight.integrations.langchain import LLMInsightCallbackHandler
chain.invoke(inputs, config={"callbacks": [LLMInsightCallbackHandler()]})

# FastAPI / any ASGI app: one trace per request; continues incoming W3C traceparent
from llminsight.integrations.fastapi import LLMInsightMiddleware
app.add_middleware(LLMInsightMiddleware, user_id_header="x-user-id")
```

Outgoing calls to other services can carry the trace: `headers={"traceparent": llminsight.get_traceparent()}`.

## Guarantees and failure behaviour

- **Never blocks:** recording a span appends to an in-memory buffer under a short lock. Network I/O happens on
  one daemon thread.
- **Never raises into your code:** serialization, redaction and transport errors are swallowed and logged on the
  `llminsight` logger. Exceptions raised by *your* code are recorded on the span and re-raised unchanged.
- **Bounded memory:** at most `max_queue_size` traces wait in memory; each string is capped at 32 000 characters
  and containers at 500 items before sending.
- **Retries:** network errors, `429` and `5xx` are retried with exponential backoff and jitter (honouring
  `Retry-After`). Other `4xx` responses (e.g. an invalid key) are logged and the batch is dropped. `413` splits the batch.
- **Exit:** an `atexit` hook flushes for up to 5 s. Short scripts and serverless handlers should call
  `llminsight.flush()` explicitly.
- **Trace status follows the root span.** A child error your code recovers from (a retried tool call) is
  recorded on its span and counted in the trace's `error_count`, but the trace is only `error` if the root failed.
- **Delivery timing:** a trace is sent when all of its spans opened in this process have ended. Spans started
  later on the same trace (late callbacks) are sent in a follow-up payload and merged by the server.
- `client.stats()` reports enqueued / sent / dropped / retried / spooled counts.

## Redaction

The server applies the project's redaction policy on ingestion. To keep data from ever leaving the process,
redact client-side as well:

```python
import re
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

def redact(value):
    if isinstance(value, str):
        return EMAIL.sub("[email]", value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value

llminsight.init(redact=redact)            # or capture_content=False to send metadata only
```

## Examples

See [`examples/`](examples): `quickstart.py` (no provider key needed), `openai_chat.py`, `anthropic_chat.py`,
`ollama_local.py`, `langchain_rag.py`, `fastapi_app.py`, `custom_pipeline.py` (manual RAG pipeline with nested spans).

## Tests

```bash
cd llminsight-sdk
python -m venv .venv && .venv/Scripts/pip install -e ".[dev]"   # bin/pip on macOS/Linux
.venv/Scripts/python -m pytest                                   # unit + integration-against-fakes
LLMINSIGHT_HOST=http://127.0.0.1:8000 LLMINSIGHT_API_KEY=lli_... .venv/Scripts/python -m pytest -m live
```
