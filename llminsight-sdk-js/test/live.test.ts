/**
 * End-to-end against a running server. Skipped unless LLMINSIGHT_LIVE_HOST and LLMINSIGHT_LIVE_API_KEY are set
 * (the key needs the `ingest` and `read` scopes):
 *
 *   LLMINSIGHT_LIVE_HOST=http://127.0.0.1:8000 LLMINSIGHT_LIVE_API_KEY=lli_… npm test
 */
import assert from "node:assert/strict";
import { it } from "node:test";

import { LLMInsight } from "../src/index.js";

const host = process.env.LLMINSIGHT_LIVE_HOST;
const apiKey = process.env.LLMINSIGHT_LIVE_API_KEY;

it("live: a trace sent by the SDK can be read back", { skip: !host || !apiKey ? "set LLMINSIGHT_LIVE_HOST and LLMINSIGHT_LIVE_API_KEY" : false }, async () => {
  const client = new LLMInsight({ host, apiKey, environment: "development", flushIntervalMs: 100 });
  const traceId = await client.trace("js-sdk-live", async (root) => {
    await client.span("generate", async (s) => {
      s.setModel("gpt-4o-mini", "openai").setUsage({ inputTokens: 100, outputTokens: 20 }).setOutput("hi");
    }, { type: "llm" });
    return root.traceId;
  }, { tags: ["js-sdk"] });
  assert.equal(await client.flush(10_000), true);
  assert.equal(client.stats().sentTraces, 1);
  const res = await fetch(`${host}/api/v1/traces/${traceId}`, { headers: { Authorization: `Bearer ${apiKey}` } });
  assert.equal(res.status, 200);
  const body = (await res.json()) as { span_count: number; tags: string[]; input_tokens: number };
  assert.equal(body.span_count, 2);
  assert.deepEqual(body.tags, ["js-sdk"]);
  assert.equal(body.input_tokens, 100);
  await client.shutdown();
});
