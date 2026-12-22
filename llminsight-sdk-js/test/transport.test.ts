import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { HttpTransport } from "../src/index.js";
import type { FetchLike, WireTrace } from "../src/index.js";

const trace = (i: number): WireTrace => ({ trace_id: `t${i}`, name: "t", environment: "test", tags: [], metadata: {}, spans: [] });

function fakeFetch(statuses: Array<number | "throw">, headers: Record<string, string> = {}) {
  const calls: Array<{ url: string; auth: string | undefined; count: number }> = [];
  const fetch: FetchLike = async (url, init) => {
    const body = JSON.parse(init.body) as { traces: WireTrace[] };
    calls.push({ url, auth: init.headers.Authorization, count: body.traces.length });
    const next = statuses.length > 1 ? statuses.shift()! : statuses[0]!;
    if (next === "throw") throw new TypeError("fetch failed");
    const status = typeof next === "number" && next === 413 && body.traces.length === 1 ? 202 : next;
    return { status, headers: { get: (n: string) => headers[n.toLowerCase()] ?? null }, text: async () => JSON.stringify({ error: { message: "nope" } }) };
  };
  return { fetch, calls };
}

const quiet = { warn: () => {} };

describe("HttpTransport", () => {
  it("batches by size and posts to the batch endpoint with the key", async () => {
    const { fetch, calls } = fakeFetch([202]);
    const t = new HttpTransport("http://api.test/", "lli_secret", { fetch, flushAt: 3, flushIntervalMs: 60_000, logger: quiet });
    for (let i = 0; i < 7; i++) t.enqueue(trace(i));
    assert.equal(await t.flush(2000), true);
    assert.deepEqual(calls.map((c) => c.count), [3, 3, 1]);
    assert.equal(calls[0]!.url, "http://api.test/api/v1/traces/batch");
    assert.equal(calls[0]!.auth, "Bearer lli_secret");
    assert.equal(t.stats.sentTraces, 7);
    await t.shutdown();
  });

  it("retries transient failures, honouring Retry-After", async () => {
    const { fetch, calls } = fakeFetch(["throw", 503, 429, 202], { "retry-after": "0" });
    const t = new HttpTransport("http://api.test", "k", { fetch, flushIntervalMs: 60_000, maxBackoffMs: 5, logger: quiet });
    t.enqueue(trace(1));
    assert.equal(await t.flush(5000), true);
    assert.equal(calls.length, 4);
    assert.equal(t.stats.retries, 3);
    assert.equal(t.stats.sentTraces, 1);
    await t.shutdown();
  });

  it("drops permanently rejected batches and gives up after maxRetries", async () => {
    const warnings: string[] = [];
    const rejected = fakeFetch([400]);
    const t = new HttpTransport("http://api.test", "lli_secret", { fetch: rejected.fetch, logger: { warn: (m) => warnings.push(m) } });
    t.enqueue(trace(1));
    await t.flush(2000);
    assert.equal(t.stats.droppedRejected, 1);
    assert.equal(rejected.calls.length, 1);
    assert.match(warnings[0]!, /HTTP 400.*nope/);
    assert.ok(!warnings.join(" ").includes("lli_secret"));
    await t.shutdown();

    const down = fakeFetch([503]);
    const t2 = new HttpTransport("http://api.test", "k", { fetch: down.fetch, maxRetries: 2, maxBackoffMs: 1, logger: quiet });
    t2.enqueue(trace(1));
    await t2.flush(2000);
    assert.equal(down.calls.length, 3);
    assert.equal(t2.stats.droppedFailed, 1);
    await t2.shutdown();
  });

  it("splits a batch on 413", async () => {
    const { fetch, calls } = fakeFetch([413]);
    const t = new HttpTransport("http://api.test", "k", { fetch, flushAt: 4, flushIntervalMs: 60_000, logger: quiet });
    for (let i = 0; i < 4; i++) t.enqueue(trace(i));
    await t.flush(2000);
    assert.deepEqual(calls.map((c) => c.count), [4, 2, 1, 1, 2, 1, 1]);
    assert.equal(t.stats.sentTraces, 4);
    await t.shutdown();
  });

  it("bounds the queue by dropping the oldest", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const sent: string[] = [];
    const fetch: FetchLike = async (_url, init) => {
      await gate;
      sent.push(...(JSON.parse(init.body) as { traces: WireTrace[] }).traces.map((x) => x.trace_id));
      return { status: 202, headers: { get: () => null }, text: async () => "" };
    };
    const t = new HttpTransport("http://api.test", "k", { fetch, flushAt: 1, maxQueueSize: 2, flushIntervalMs: 60_000, logger: quiet });
    for (let i = 0; i < 5; i++) t.enqueue(trace(i));
    release();
    await t.flush(2000);
    assert.equal(t.stats.droppedOverflow, 2);
    assert.deepEqual(sent, ["t0", "t3", "t4"]); // t0 was already in flight
    await t.shutdown();
  });

  it("flush times out instead of hanging, and shutdown stops accepting work", async () => {
    const fetch: FetchLike = () => new Promise(() => {});
    const t = new HttpTransport("http://api.test", "k", { fetch, timeoutMs: 60_000, logger: quiet });
    t.enqueue(trace(1));
    assert.equal(await t.flush(50), false);
    await t.shutdown(50);
    t.enqueue(trace(2));
    assert.equal(t.stats.droppedFailed, 1);
  });
});
