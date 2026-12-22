/**
 * OpenAI (and OpenAI-compatible servers through the `openai` package): records `chat.completions.create` calls as
 * `llm` spans with messages, output, model, token usage and time to first token. Streaming is supported; pass
 * `stream_options: { include_usage: true }` to get token counts for streamed calls.
 *
 *   import OpenAI from "openai";
 *   import { wrapOpenAI } from "llminsight";
 *   const openai = wrapOpenAI(new OpenAI());
 *
 * The `openai` package is not a dependency: the wrapper is duck-typed.
 */

import type { Span } from "../client.js";
import { paramsOf, proxyStream, resolveClient } from "./common.js";
import type { WrapOptions } from "./common.js";

type AnyFn = (...args: unknown[]) => unknown;

interface ChatChoice {
  message?: { content?: string | null; tool_calls?: unknown; role?: string };
  delta?: { content?: string | null; tool_calls?: unknown };
  finish_reason?: string | null;
}

interface ChatResponse {
  model?: string;
  choices?: ChatChoice[];
  usage?: { prompt_tokens?: number; completion_tokens?: number } | null;
}

export function providerFromBaseURL(baseURL: unknown): string {
  const url = typeof baseURL === "string" ? baseURL : "";
  return !url || url.includes("api.openai.com") ? "openai" : "openai_compatible";
}

export function wrapOpenAI<T extends object>(openai: T, options: WrapOptions = {}): T {
  const completions = (openai as { chat?: { completions?: { create?: AnyFn } } }).chat?.completions;
  if (!completions || typeof completions.create !== "function") return openai;
  const create = completions.create.bind(completions);
  const provider = providerFromBaseURL((openai as { baseURL?: unknown }).baseURL);

  const patched = function (body: Record<string, unknown>, ...rest: unknown[]): unknown {
    let span: Span;
    try {
      span = resolveClient(options).startSpan(options.name ?? "openai.chat.completions", {
        type: "llm",
        provider,
        model: typeof body?.model === "string" ? body.model : undefined,
        input: body?.messages,
        metadata: { ...paramsOf(body ?? {}), ...(options.metadata ?? {}), ...(body?.stream ? { stream: true } : {}) },
      });
    } catch {
      return create(body, ...rest);
    }
    let result: unknown;
    try {
      result = span.run(() => create(body, ...rest));
    } catch (err) {
      span.recordException(err);
      span.end();
      throw err;
    }
    return Promise.resolve(result).then(
      (res) => {
        if (body?.stream) return observeStream(span, res as object);
        try {
          recordResponse(span, res as ChatResponse);
        } catch {
          /* never throw */
        }
        span.end();
        return res;
      },
      (err: unknown) => {
        span.recordException(err);
        span.end();
        throw err;
      },
    );
  };

  (completions as { create: AnyFn }).create = patched as AnyFn;
  return openai;
}

function recordResponse(span: Span, res: ChatResponse): void {
  span.setModel(res?.model);
  const choice = res?.choices?.[0];
  if (choice?.message) {
    span.setOutput(choice.message.tool_calls ? { content: choice.message.content ?? null, tool_calls: choice.message.tool_calls } : choice.message.content);
  }
  if (choice?.finish_reason) span.setMetadata({ finish_reason: choice.finish_reason });
  if (res?.usage) span.setUsage({ inputTokens: res.usage.prompt_tokens, outputTokens: res.usage.completion_tokens });
}

function observeStream<S extends object>(span: Span, stream: S): S {
  const parts: string[] = [];
  let finish: string | null | undefined;
  return proxyStream(
    stream,
    span,
    (s, chunk) => {
      const c = chunk as ChatResponse;
      if (c.model) s.setModel(c.model);
      const choice = c.choices?.[0];
      if (choice?.delta?.content) parts.push(choice.delta.content);
      if (choice?.finish_reason) finish = choice.finish_reason;
      if (c.usage) s.setUsage({ inputTokens: c.usage.prompt_tokens, outputTokens: c.usage.completion_tokens });
    },
    (s) => {
      s.setOutput(parts.join(""));
      if (finish) s.setMetadata({ finish_reason: finish });
    },
  );
}
