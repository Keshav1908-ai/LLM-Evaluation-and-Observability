import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { LLMInsight, MemoryTransport, wrapAnthropic, wrapOpenAI } from "../src/index.js";

function setup() {
  const transport = new MemoryTransport();
  return { client: new LLMInsight({ transport }), transport };
}

async function* events<T>(items: T[]) {
  for (const i of items) {
    await new Promise((r) => setTimeout(r, 1));
    yield i;
  }
}

/** Mimics the SDK stream objects: async iterable plus extra helpers that must stay reachable. */
function fakeStream<T>(items: T[]) {
  return { controller: { abort() {} }, [Symbol.asyncIterator]: () => events(items) };
}

describe("wrapOpenAI", () => {
  it("records a chat completion", async () => {
    const { client, transport } = setup();
    const openai = {
      baseURL: "https://api.openai.com/v1",
      chat: {
        completions: {
          async create(body: Record<string, unknown>) {
            return {
              model: `${body.model}-2024`, choices: [{ message: { role: "assistant", content: "Hi!" }, finish_reason: "stop" }],
              usage: { prompt_tokens: 12, completion_tokens: 3 },
            };
          },
        },
      },
    };
    const wrapped = wrapOpenAI(openai, { client });
    const res = (await wrapped.chat.completions.create({ model: "gpt-4o", messages: [{ role: "user", content: "hello" }], temperature: 0.2 })) as {
      choices: Array<{ message: { content: string } }>;
    };
    assert.equal(res.choices[0]!.message.content, "Hi!");
    const s = transport.spans[0]!;
    assert.equal(s.type, "llm");
    assert.equal(s.provider, "openai");
    assert.equal(s.model, "gpt-4o-2024");
    assert.deepEqual(s.input, [{ role: "user", content: "hello" }]);
    assert.equal(s.output, "Hi!");
    assert.equal(s.input_tokens, 12);
    assert.equal(s.output_tokens, 3);
    assert.deepEqual(s.metadata, { temperature: 0.2, finish_reason: "stop" });
  });

  it("records streams and errors, and labels compatible servers", async () => {
    const { client, transport } = setup();
    const chunks = [
      { model: "llama3", choices: [{ delta: { content: "Hel" } }] },
      { model: "llama3", choices: [{ delta: { content: "lo" }, finish_reason: "stop" }] },
      { model: "llama3", choices: [], usage: { prompt_tokens: 5, completion_tokens: 2 } },
    ];
    const openai = {
      baseURL: "http://localhost:11434/v1",
      chat: {
        completions: {
          async create(body: Record<string, unknown>) {
            if (body.model === "boom") throw Object.assign(new Error("Unauthorized"), { status: 401 });
            return fakeStream(chunks);
          },
        },
      },
    };
    const wrapped = wrapOpenAI(openai, { client });
    const stream = (await wrapped.chat.completions.create({ model: "llama3", messages: [], stream: true })) as ReturnType<typeof fakeStream>;
    assert.equal(typeof stream.controller.abort, "function");
    let text = "";
    for await (const c of stream as AsyncIterable<{ choices: Array<{ delta?: { content?: string } }> }>) text += c.choices[0]?.delta?.content ?? "";
    assert.equal(text, "Hello");
    const s = transport.spans[0]!;
    assert.equal(s.provider, "openai_compatible");
    assert.equal(s.output, "Hello");
    assert.equal(s.output_tokens, 2);
    assert.ok(s.time_to_first_token_ms !== undefined);
    assert.equal(s.metadata.stream, true);

    await assert.rejects(wrapped.chat.completions.create({ model: "boom", messages: [] }), /Unauthorized/);
    const e = transport.spans[1]!;
    assert.equal(e.status, "error");
    assert.equal(e.error?.category, "auth");
  });

  it("nests under the active span", async () => {
    const { client, transport } = setup();
    const openai = wrapOpenAI({ chat: { completions: { create: async (_body: unknown) => ({ choices: [] }) } } }, { client });
    await client.trace("agent", () => openai.chat.completions.create({ model: "m", messages: [] }));
    const p = transport.payloads[0]!;
    assert.equal(p.spans.length, 2);
    const root = p.spans.find((s) => s.name === "agent")!;
    assert.equal(p.spans.find((s) => s.type === "llm")!.parent_span_id, root.span_id);
  });
});

describe("wrapAnthropic", () => {
  it("records messages and streams", async () => {
    const { client, transport } = setup();
    const anthropic = {
      messages: {
        async create(body: Record<string, unknown>) {
          if (body.stream) {
            return fakeStream([
              { type: "message_start", message: { model: "claude-haiku-4-5", usage: { input_tokens: 9, output_tokens: 1 } } },
              { type: "content_block_delta", delta: { type: "text_delta", text: "Bon" } },
              { type: "content_block_delta", delta: { type: "text_delta", text: "jour" } },
              { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 4 } },
            ]);
          }
          return {
            model: "claude-haiku-4-5", stop_reason: "tool_use", usage: { input_tokens: 20, output_tokens: 6 },
            content: [{ type: "text", text: "Checking." }, { type: "tool_use", name: "weather", input: { city: "Paris" } }],
          };
        },
      },
    };
    const wrapped = wrapAnthropic(anthropic, { client });
    await wrapped.messages.create({ model: "claude-haiku-4-5", system: "Be brief.", messages: [{ role: "user", content: "Weather?" }], max_tokens: 50 });
    const s = transport.spans[0]!;
    assert.equal(s.provider, "anthropic");
    assert.deepEqual(s.input, { system: "Be brief.", messages: [{ role: "user", content: "Weather?" }] });
    assert.deepEqual(s.output, { text: "Checking.", tool_calls: [{ name: "weather", input: { city: "Paris" } }] });
    assert.equal(s.input_tokens, 20);
    assert.equal(s.metadata.max_tokens, 50);

    const stream = await wrapped.messages.create({ model: "claude-haiku-4-5", messages: [], stream: true });
    for await (const _ of stream as AsyncIterable<unknown>) {
      /* consume */
    }
    const st = transport.spans[1]!;
    assert.equal(st.output, "Bonjour");
    assert.equal(st.input_tokens, 9);
    assert.equal(st.output_tokens, 4);
    assert.equal(st.metadata.stop_reason, "end_turn");
  });
});
