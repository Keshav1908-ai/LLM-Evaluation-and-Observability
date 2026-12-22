/**
 * Anthropic: records `messages.create` calls as `llm` spans (system prompt + messages, text output, model, token
 * usage, time to first token). Streaming (`stream: true`) is supported.
 *
 *   import Anthropic from "@anthropic-ai/sdk";
 *   import { wrapAnthropic } from "llminsight";
 *   const anthropic = wrapAnthropic(new Anthropic());
 *
 * The `@anthropic-ai/sdk` package is not a dependency: the wrapper is duck-typed.
 */

import type { Span } from "../client.js";
import { paramsOf, proxyStream, resolveClient } from "./common.js";
import type { WrapOptions } from "./common.js";

type AnyFn = (...args: unknown[]) => unknown;

interface ContentBlock {
  type: string;
  text?: string;
  name?: string;
  input?: unknown;
}

interface MessageResponse {
  model?: string;
  content?: ContentBlock[];
  stop_reason?: string | null;
  usage?: { input_tokens?: number; output_tokens?: number };
}

export function wrapAnthropic<T extends object>(anthropic: T, options: WrapOptions = {}): T {
  const messages = (anthropic as { messages?: { create?: AnyFn } }).messages;
  if (!messages || typeof messages.create !== "function") return anthropic;
  const create = messages.create.bind(messages);

  const patched = function (body: Record<string, unknown>, ...rest: unknown[]): unknown {
    let span: Span;
    try {
      const input = body?.system !== undefined ? { system: body.system, messages: body.messages } : body?.messages;
      span = resolveClient(options).startSpan(options.name ?? "anthropic.messages", {
        type: "llm",
        provider: "anthropic",
        model: typeof body?.model === "string" ? body.model : undefined,
        input,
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
          recordMessage(span, res as MessageResponse);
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

  (messages as { create: AnyFn }).create = patched as AnyFn;
  return anthropic;
}

function outputOf(blocks: ContentBlock[] | undefined): unknown {
  if (!blocks?.length) return null;
  const text = blocks.filter((b) => b.type === "text").map((b) => b.text ?? "").join("");
  const tools = blocks.filter((b) => b.type === "tool_use").map((b) => ({ name: b.name, input: b.input }));
  return tools.length ? { text, tool_calls: tools } : text;
}

function recordMessage(span: Span, res: MessageResponse): void {
  span.setModel(res?.model);
  span.setOutput(outputOf(res?.content));
  if (res?.stop_reason) span.setMetadata({ stop_reason: res.stop_reason });
  if (res?.usage) span.setUsage({ inputTokens: res.usage.input_tokens, outputTokens: res.usage.output_tokens });
}

interface StreamEvent {
  type: string;
  message?: MessageResponse;
  delta?: { type?: string; text?: string; stop_reason?: string | null };
  usage?: { output_tokens?: number; input_tokens?: number };
}

function observeStream<S extends object>(span: Span, stream: S): S {
  const parts: string[] = [];
  let stopReason: string | null | undefined;
  return proxyStream(
    stream,
    span,
    (s, raw) => {
      const e = raw as StreamEvent;
      if (e.type === "message_start" && e.message) {
        s.setModel(e.message.model);
        if (e.message.usage) s.setUsage({ inputTokens: e.message.usage.input_tokens, outputTokens: e.message.usage.output_tokens });
      } else if (e.type === "content_block_delta" && e.delta?.type === "text_delta" && e.delta.text) {
        parts.push(e.delta.text);
      } else if (e.type === "message_delta") {
        if (e.delta?.stop_reason) stopReason = e.delta.stop_reason;
        if (e.usage?.output_tokens !== undefined) s.setUsage({ outputTokens: e.usage.output_tokens });
      }
    },
    (s) => {
      s.setOutput(parts.join(""));
      if (stopReason) s.setMetadata({ stop_reason: stopReason });
    },
  );
}
