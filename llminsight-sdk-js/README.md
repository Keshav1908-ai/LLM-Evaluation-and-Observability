# llminsight (TypeScript / Node.js SDK)

Trace LLM applications into LLMInsight from Node.js 18+. This SDK has the same behaviour as the Python SDK: nested spans, deterministic sampling, content capture switch, redaction hook, and non-blocking batched delivery that never throws into your code.

It has no runtime dependencies.

## Install

From this repository:

```bash
cd llminsight-sdk-js
npm install
npm run build
# in your app
npm install /path/to/llminsight-sdk-js
```

## Configure

Create an API key with the `ingest` scope in **Settings → API keys**. Then either set environment variables:

```bash
export LLMINSIGHT_API_KEY="lli_…"
export LLMINSIGHT_HOST="http://127.0.0.1:8000"   # the API server, not the web app
```

or pass options to `init`:

```ts
import * as llminsight from "llminsight";

llminsight.init({
  environment: "development",  // LLMINSIGHT_ENVIRONMENT, default "production"
  release: "2026.12.1",        // stored as trace metadata.release
  sampleRate: 1,               // 0–1, decided per trace id
  captureContent: true,        // false: never send inputs/outputs
  redact: (v) => v,            // applied to inputs, outputs and metadata
});
```

Without an API key the SDK is disabled, and every span becomes a cheap no-op.

## Trace your code

```ts
import { observe, trace, span, updateCurrentTrace, flush } from "llminsight";

const retrieve = observe(async (question: string) => searchDocs(question), { type: "retrieval" });

const answer = observe(async (question: string) => {
  updateCurrentTrace({ sessionId: "sess-42", userId: "user-7", tags: ["support"] });
  const docs = await retrieve(question);
  return generate(question, docs);
}, { name: "support-agent", type: "agent" });

await answer("How do I reset my password?");
```

`observe` wraps sync functions, async functions and (async) generator functions. For a generator, the span stays open until the generator is exhausted or closed, and records the time to first item. Exceptions are recorded on the span and rethrown unchanged.

Use explicit blocks when a wrapper doesn't fit:

```ts
await trace("checkout", async (root) => {
  root.setInput(cart);
  await span("charge-card", async (s) => {
    s.setMetadata({ provider: "stripe" });
    await charge(cart);
  }, { type: "tool" });
}, { sessionId, tags: ["checkout"] });
```

Span methods: `setInput`, `setOutput`, `setModel(model, provider)`, `setUsage({ inputTokens, outputTokens })`, `setTimeToFirstToken(ms)`, `markFirstToken()`, `setMetadata`, `setStatus`, `recordException`, `updateTrace`, `end`.

## Provider integrations

The integrations are duck-typed, so the provider packages are not dependencies of this SDK.

```ts
import OpenAI from "openai";
import Anthropic from "@anthropic-ai/sdk";
import { wrapOpenAI, wrapAnthropic } from "llminsight";

const openai = wrapOpenAI(new OpenAI());          // chat.completions.create, streaming included
const anthropic = wrapAnthropic(new Anthropic()); // messages.create, streaming included
```

Each call becomes an `llm` span with messages, output, model, token usage, finish reason and time to first token. It is nested under whatever span is active.

- OpenAI-compatible servers (Ollama, vLLM, LM Studio) used through the `openai` package are labelled `openai_compatible`.
- For token counts on streamed OpenAI calls, pass `stream_options: { include_usage: true }`.
- The wrapped `create` returns a plain promise. The provider's `APIPromise` helpers (`withResponse`, `asResponse`) are not available on wrapped calls.

## Distributed traces

```ts
// Service A: propagate
fetch(url, { headers: { traceparent: currentSpan()?.traceparent ?? "" } });

// Service B: continue
const [, traceId, parentSpanId] = req.headers.traceparent?.split("-") ?? [];
const s = client.startSpan("handle-request", { traceId, parentSpanId });
```

Sampling is decided from the trace id, so every service keeps or drops the same traces.

## Delivery

- Spans are buffered per trace and sent when the trace's last local span ends.
- Batches go out by size (`flushAt`, default 50) or every `flushIntervalMs` (default 1000) to `POST /api/v1/traces/batch`.
- Network errors, 429 and 5xx are retried with exponential backoff and jitter, honouring `Retry-After`. A 413 splits the batch. Other 4xx responses are dropped and logged, without the API key.
- The queue is bounded (`maxQueueSize`, default 10 000). When it is full, the oldest traces are dropped; `client.stats()` reports the count.
- Timers are `unref`'d, so the SDK never keeps a process alive. On `beforeExit` it flushes automatically.

In serverless functions and scripts that call `process.exit`, flush explicitly:

```ts
await llminsight.flush();     // or: await llminsight.shutdown();
```

## Tests

```bash
npm test                                   # unit tests (node:test)
LLMINSIGHT_LIVE_HOST=http://127.0.0.1:8000 \
LLMINSIGHT_LIVE_API_KEY=lli_… npm run test:live   # against a running server (key needs ingest + read)
```

In your own tests, use `new LLMInsight({ transport: new MemoryTransport() })` and assert on `transport.payloads`.
