import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { LLMInsight, MemoryTransport, currentSpan, toJsonable } from "../src/index.js";

function setup(options: ConstructorParameters<typeof LLMInsight>[0] = {}) {
  const transport = new MemoryTransport();
  const client = new LLMInsight({ transport, environment: "test", ...options });
  return { client, transport };
}

const tick = () => new Promise((r) => setTimeout(r, 5));

describe("spans and traces", () => {
  it("nests async spans through observe and sends one payload per trace", async () => {
    const { client, transport } = setup({ release: "1.2.3" });
    const retrieve = client.observe(async (q: string) => {
      await tick();
      return [`doc about ${q}`];
    }, { name: "retrieve", type: "retrieval" });
    const generate = client.observe(async (docs: string[]) => `answer from ${docs.length} docs`, { name: "generate", type: "llm", model: "gpt-4o" });
    const agent = client.observe(async (q: string) => {
      currentSpan()?.updateTrace({ sessionId: "s-1", userId: "u-1", tags: ["rag", "rag", "support"] });
      return generate(await retrieve(q));
    }, { name: "agent", type: "agent" });

    assert.equal(await agent("refunds"), "answer from 1 docs");
    assert.equal(transport.payloads.length, 1);
    const p = transport.payloads[0]!;
    assert.match(p.trace_id, /^[0-9a-f]{32}$/);
    assert.equal(p.name, "agent");
    assert.equal(p.environment, "test");
    assert.equal(p.session_id, "s-1");
    assert.equal(p.user_id, "u-1");
    assert.deepEqual(p.tags, ["rag", "support"]);
    assert.deepEqual(p.metadata, { release: "1.2.3" });
    assert.equal(p.input, "refunds");
    assert.equal(p.output, "answer from 1 docs");
    assert.equal(p.status, "ok");
    const byName = Object.fromEntries(p.spans.map((s) => [s.name, s]));
    assert.equal(byName.agent!.parent_span_id, null);
    assert.equal(byName.retrieve!.parent_span_id, byName.agent!.span_id);
    assert.equal(byName.generate!.parent_span_id, byName.agent!.span_id);
    assert.equal(byName.generate!.model, "gpt-4o");
    assert.deepEqual(byName.retrieve!.output, ["doc about refunds"]);
    for (const s of p.spans) assert.ok(s.end_time && s.end_time >= s.start_time);
  });

  it("keeps concurrent traces apart", async () => {
    const { client, transport } = setup();
    const leaf = client.observe(async (n: number) => {
      await tick();
      return n;
    }, { name: "leaf" });
    const root = client.observe(async (n: number) => Promise.all([leaf(n), leaf(n + 1)]), { name: "root" });
    await Promise.all([root(1), root(10), root(100)]);
    assert.equal(transport.payloads.length, 3);
    for (const p of transport.payloads) {
      assert.equal(p.spans.length, 3);
      const rootSpan = p.spans.find((s) => s.name === "root")!;
      assert.ok(p.spans.filter((s) => s.name === "leaf").every((s) => s.parent_span_id === rootSpan.span_id));
    }
  });

  it("records exceptions, rethrows them unchanged, and the trace status follows the root", async () => {
    const { client, transport } = setup();
    class RateLimit extends Error {
      status = 429;
      override name = "RateLimit";
    }
    const flaky = client.observe(async () => {
      throw new RateLimit("slow down");
    }, { name: "tool", type: "tool" });
    const root = client.observe(async () => {
      try {
        await flaky();
      } catch {
        return "recovered";
      }
    }, { name: "root" });
    assert.equal(await root(), "recovered");
    const p = transport.payloads[0]!;
    const tool = p.spans.find((s) => s.name === "tool")!;
    assert.equal(tool.status, "error");
    assert.equal(tool.error?.type, "RateLimit");
    assert.equal(tool.error?.message, "slow down");
    assert.equal(tool.error?.category, "rate_limit");
    assert.equal(p.status, "ok");

    const failing = client.observe(() => {
      throw new TypeError("bad");
    }, { name: "sync-fail" });
    assert.throws(() => failing(), TypeError);
    assert.equal(transport.payloads[1]!.status, "error");
  });

  it("supports trace(), span() and manual spans", async () => {
    const { client, transport } = setup();
    const out = await client.trace("checkout", async (root) => {
      root.setInput({ cart: 3 });
      await client.span("charge", async (s) => {
        s.setModel("claude-haiku-4-5", "anthropic").setUsage({ inputTokens: 10, outputTokens: 4 }).setTimeToFirstToken(120.4);
      }, { type: "llm" });
      const manual = client.startSpan("db-write", { type: "database" });
      manual.setMetadata({ table: "orders" }).end();
      return "ok";
    }, { sessionId: "sess", tags: ["checkout"], name: "Checkout flow" });
    assert.equal(out, "ok");
    const p = transport.payloads[0]!;
    assert.equal(p.name, "Checkout flow");
    assert.deepEqual(p.input, { cart: 3 });
    const charge = p.spans.find((s) => s.name === "charge")!;
    assert.equal(charge.provider, "anthropic");
    assert.equal(charge.input_tokens, 10);
    assert.equal(charge.time_to_first_token_ms, 120);
    assert.equal(p.spans.find((s) => s.name === "db-write")!.type, "database");
    assert.equal(p.spans.find((s) => s.name === "checkout")!.type, "agent");
  });

  it("keeps async generator spans open until exhausted", async () => {
    const { client, transport } = setup();
    const stream = client.observe(async function* tokens(n: number) {
      for (let i = 0; i < n; i++) {
        await tick();
        yield `t${i}`;
      }
    }, { type: "llm" });
    const seen: string[] = [];
    for await (const t of stream(3)) {
      seen.push(t);
      assert.equal(transport.payloads.length, 0);
    }
    assert.deepEqual(seen, ["t0", "t1", "t2"]);
    const s = transport.payloads[0]!.spans[0]!;
    assert.equal(s.name, "tokens");
    assert.deepEqual(s.output, ["t0", "t1", "t2"]);
    assert.ok(s.time_to_first_token_ms !== undefined);

    // Breaking out early still ends the span.
    for await (const _ of stream(5)) break;
    assert.equal(transport.payloads.length, 2);
    assert.deepEqual(transport.payloads[1]!.spans[0]!.output, ["t0"]);
  });

  it("continues a remote parent and emits a traceparent", () => {
    const { client, transport } = setup();
    const span = client.startSpan("handler", { traceId: "4bf92f3577b34da6a3ce929d0e0e4736", parentSpanId: "00f067aa0ba902b7" });
    assert.match(span.traceparent, /^00-4bf92f3577b34da6a3ce929d0e0e4736-[0-9a-f]{16}-01$/);
    span.end();
    const p = transport.payloads[0]!;
    assert.equal(p.trace_id, "4bf92f3577b34da6a3ce929d0e0e4736");
    assert.equal(p.spans[0]!.parent_span_id, "00f067aa0ba902b7");
  });
});

describe("privacy and sampling", () => {
  it("captureContent=false drops inputs and outputs", async () => {
    const { client, transport } = setup({ captureContent: false });
    await client.observe(async (secret: string) => `echo ${secret}`, { name: "f" })("hunter2");
    const p = transport.payloads[0]!;
    assert.ok(!("input" in p) && !("output" in p));
    assert.ok(!("input" in p.spans[0]!) && !("output" in p.spans[0]!));
  });

  it("applies the redact hook and drops values when it throws", async () => {
    const redact = (v: unknown) => JSON.parse(JSON.stringify(v).replace(/[\w.]+@[\w.]+/g, "[email]"));
    const { client, transport } = setup({ redact });
    await client.observe((x: string) => x, { name: "f" })("mail jane@corp.com");
    assert.equal(transport.payloads[0]!.spans[0]!.input, "mail [email]");

    const broken = setup({ redact: () => { throw new Error("nope"); } });
    broken.client.observe((x: string) => x, { name: "f" })("secret");
    assert.equal(broken.transport.payloads[0]!.spans[0]!.input, "[redaction failed]");
  });

  it("samples whole traces deterministically", async () => {
    const none = setup({ sampleRate: 0 });
    const fn = none.client.observe(() => none.client.observe(() => 1, { name: "child" })(), { name: "root" });
    assert.equal(fn(), 1);
    assert.equal(none.transport.payloads.length, 0);

    const half = setup({ sampleRate: 0.5 });
    for (let i = 0; i < 400; i++) half.client.startSpan(`s${i}`).end();
    const n = half.transport.payloads.length;
    assert.ok(n > 140 && n < 260, `sampled ${n}/400`);
  });

  it("is a silent no-op without an API key", async () => {
    const warnings: string[] = [];
    const client = new LLMInsight({ apiKey: undefined, logger: { warn: (m) => warnings.push(m) } });
    // An env key would enable it; this test only holds when LLMINSIGHT_API_KEY is unset.
    if (process.env.LLMINSIGHT_API_KEY) return;
    assert.equal(client.enabled, false);
    assert.equal(await client.observe(async () => 42)(), 42);
    assert.equal(warnings.length, 1);
    assert.equal(await client.flush(), true);
  });

  it("toJsonable bounds and survives hostile values", () => {
    const circular: Record<string, unknown> = { a: 1 };
    circular.self = circular;
    const out = toJsonable({ circular, big: "x".repeat(40_000), n: NaN, b: 10n, d: new Date(0), m: new Map([["k", 1]]), f() {} }) as Record<string, unknown>;
    assert.equal((out.circular as Record<string, unknown>).self, "<circular>");
    assert.match(out.big as string, /truncated 8000 chars/);
    assert.equal(out.n, "NaN");
    assert.equal(out.b, "10");
    assert.equal(out.d, "1970-01-01T00:00:00.000Z");
    assert.deepEqual(out.m, { k: 1 });
    assert.equal(out.f, "<function f>");
  });
});
