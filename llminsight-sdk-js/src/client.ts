/** The SDK client: configuration, spans, context propagation, sampling, redaction and delivery. */

import { AsyncLocalStorage } from "node:async_hooks";
import { createHash, randomBytes } from "node:crypto";

import { SPAN_TYPES, errorToWire, toJsonable } from "./schemas.js";
import type { SpanStatus, SpanType, WireError, WireSpan, WireTrace } from "./schemas.js";
import { HttpTransport, consoleLogger } from "./transport.js";
import type { FetchLike, Logger, Transport, TransportStats } from "./transport.js";

// "127.0.0.1", not "localhost": on Windows localhost resolves to ::1 first and each connection stalls ~2 s.
export const DEFAULT_HOST = "http://127.0.0.1:8000";

export interface LLMInsightOptions {
  /** Project API key (`lli_…`) with the `ingest` scope. Defaults to LLMINSIGHT_API_KEY. */
  apiKey?: string;
  /** API server base URL. Defaults to LLMINSIGHT_HOST, then http://127.0.0.1:8000. */
  host?: string;
  /** Defaults to LLMINSIGHT_ENVIRONMENT, then "production". */
  environment?: string;
  /** Stored as trace metadata.release. Defaults to LLMINSIGHT_RELEASE. */
  release?: string;
  /** Set false to turn every span into a no-op. Defaults to LLMINSIGHT_ENABLED (true). */
  enabled?: boolean;
  /** 0–1, decided per trace from the trace id (every service makes the same choice). Defaults to LLMINSIGHT_SAMPLE_RATE. */
  sampleRate?: number;
  /** When false, inputs and outputs are never sent (timing, tokens, cost and metadata still are). */
  captureContent?: boolean;
  /** Applied to every input, output and metadata value before it leaves the process. If it throws, the value is dropped. */
  redact?: (value: unknown) => unknown;
  flushAt?: number;
  flushIntervalMs?: number;
  maxQueueSize?: number;
  timeoutMs?: number;
  maxRetries?: number;
  /** Replace delivery entirely (e.g. MemoryTransport in tests). */
  transport?: Transport;
  /** Custom fetch implementation for the HTTP transport. */
  fetch?: FetchLike;
  logger?: Logger;
}

export interface SpanOptions {
  type?: SpanType;
  input?: unknown;
  model?: string;
  provider?: string;
  metadata?: Record<string, unknown>;
  /** Explicit parent. `null` forces a new trace. Defaults to the active span. */
  parent?: Span | null;
  /** Continue a remote trace (e.g. from a W3C traceparent header) when there is no local parent. */
  traceId?: string;
  parentSpanId?: string;
}

export interface TraceFields {
  name?: string;
  sessionId?: string;
  userId?: string;
  requestId?: string;
  tags?: string[];
  metadata?: Record<string, unknown>;
  input?: unknown;
  output?: unknown;
  promptVersionId?: string;
}

export interface Usage {
  inputTokens?: number;
  outputTokens?: number;
}

const storage = new AsyncLocalStorage<Span>();

export function newTraceId(): string {
  return randomBytes(16).toString("hex");
}

export function newSpanId(): string {
  return randomBytes(8).toString("hex");
}

/** The span active in the current async context, if any. */
export function currentSpan(): Span | undefined {
  return storage.getStore();
}

interface SpanRecord {
  spanId: string;
  traceId: string;
  parentSpanId: string | null;
  name: string;
  type: SpanType;
  startTime: Date;
  endTime: Date | null;
  provider?: string;
  model?: string;
  input?: unknown;
  output?: unknown;
  ttftMs?: number;
  inputTokens?: number;
  outputTokens?: number;
  status: SpanStatus;
  error?: WireError;
  metadata: Record<string, unknown>;
}

interface TraceAttributes {
  name: string;
  nameExplicit: boolean;
  environment: string;
  tags: Set<string>;
  metadata: Record<string, unknown>;
  sessionId?: string;
  userId?: string;
  requestId?: string;
  input?: unknown;
  output?: unknown;
  promptVersionId?: string;
}

/**
 * Spans of one trace that finished in this process and have not been sent yet. The buffer is sent when every
 * locally open span of the trace has ended; spans ending later go in a follow-up payload, which the server
 * merges by trace id.
 */
class TraceBuffer {
  rootSpanId: string | null = null;
  private spans: SpanRecord[] = [];
  private open = 0;

  constructor(
    readonly traceId: string,
    readonly attrs: TraceAttributes,
  ) {}

  opened(): void {
    this.open++;
  }

  closed(record: SpanRecord): WireTrace | null {
    this.spans.push(record);
    this.open--;
    if (this.open > 0) return null;
    const spans = this.spans;
    this.spans = [];
    return this.toWire(spans);
  }

  private toWire(records: SpanRecord[]): WireTrace {
    const a = this.attrs;
    const spans = records.map(spanToWire);
    const out: WireTrace = {
      trace_id: this.traceId,
      name: (a.name || spans[0]?.name || "trace").slice(0, 300),
      environment: a.environment.slice(0, 60),
      tags: [...a.tags].sort().slice(0, 50),
      metadata: toJsonable(a.metadata) as Record<string, unknown>,
      spans,
    };
    if (a.sessionId) out.session_id = a.sessionId;
    if (a.userId) out.user_id = a.userId;
    if (a.requestId) out.request_id = a.requestId;
    if (a.promptVersionId) out.prompt_version_id = a.promptVersionId;
    if (a.input !== undefined) out.input = toJsonable(a.input);
    if (a.output !== undefined) out.output = toJsonable(a.output);
    const root = spans.find((s) => s.span_id === this.rootSpanId);
    if (root) {
      // The trace's input/output default to the root span's; its status follows the root span, so a child error
      // the code recovered from (a retried tool call) is counted but does not fail the trace.
      if (out.input === undefined && root.input !== undefined) out.input = root.input;
      if (out.output === undefined && root.output !== undefined) out.output = root.output;
      out.status = root.status;
    }
    return out;
  }
}

function spanToWire(r: SpanRecord): WireSpan {
  const out: WireSpan = {
    span_id: r.spanId,
    parent_span_id: r.parentSpanId,
    name: r.name.slice(0, 300) || "span",
    type: (SPAN_TYPES as readonly string[]).includes(r.type) ? r.type : "custom",
    start_time: r.startTime.toISOString(),
    end_time: r.endTime ? r.endTime.toISOString() : null,
    status: r.status,
    metadata: toJsonable(r.metadata) as Record<string, unknown>,
  };
  if (r.provider) out.provider = r.provider.slice(0, 40);
  if (r.model) out.model = r.model.slice(0, 200);
  if (r.input !== undefined) out.input = toJsonable(r.input);
  if (r.output !== undefined) out.output = toJsonable(r.output);
  if (r.ttftMs !== undefined) out.time_to_first_token_ms = Math.max(0, Math.round(r.ttftMs));
  if (r.inputTokens !== undefined) out.input_tokens = Math.max(0, Math.round(r.inputTokens));
  if (r.outputTokens !== undefined) out.output_tokens = Math.max(0, Math.round(r.outputTokens));
  if (r.error) out.error = r.error;
  return out;
}

/**
 * A timed operation. Every method is safe on a non-recording span (SDK disabled or trace not sampled),
 * and nothing here throws into the host application.
 */
export class Span {
  private ended = false;

  /** @internal */
  constructor(
    private readonly client: LLMInsight,
    private readonly record: SpanRecord,
    /** @internal */ readonly buffer: TraceBuffer | null,
  ) {}

  get traceId(): string {
    return this.record.traceId;
  }

  get spanId(): string {
    return this.record.spanId;
  }

  get isRecording(): boolean {
    return this.buffer !== null && !this.ended;
  }

  /** W3C traceparent for propagating this trace to downstream services. */
  get traceparent(): string {
    const traceId = /^[0-9a-f]{32}$/.test(this.traceId) ? this.traceId : createHash("sha256").update(this.traceId).digest("hex").slice(0, 32);
    return `00-${traceId}-${this.spanId.padStart(16, "0").slice(-16)}-${this.buffer ? "01" : "00"}`;
  }

  setInput(value: unknown): this {
    this.record.input = value;
    return this;
  }

  setOutput(value: unknown): this {
    this.record.output = value;
    return this;
  }

  setModel(model: string | undefined, provider?: string): this {
    if (model) this.record.model = model;
    if (provider) this.record.provider = provider;
    return this;
  }

  setUsage(usage: Usage): this {
    if (typeof usage.inputTokens === "number") this.record.inputTokens = usage.inputTokens;
    if (typeof usage.outputTokens === "number") this.record.outputTokens = usage.outputTokens;
    return this;
  }

  /** Time to first token, in milliseconds from span start. */
  setTimeToFirstToken(ms: number): this {
    this.record.ttftMs = ms;
    return this;
  }

  /** Mark the first streamed token now. */
  markFirstToken(): this {
    if (this.record.ttftMs === undefined) this.record.ttftMs = Date.now() - this.record.startTime.getTime();
    return this;
  }

  setMetadata(metadata: Record<string, unknown>): this {
    Object.assign(this.record.metadata, metadata);
    return this;
  }

  setStatus(status: SpanStatus, message?: string): this {
    this.record.status = status;
    if (status === "error" && message && !this.record.error) this.record.error = { message };
    return this;
  }

  recordException(err: unknown, category?: string): this {
    try {
      this.record.status = "error";
      this.record.error = errorToWire(err, category);
    } catch {
      /* never throw */
    }
    return this;
  }

  /** Set trace-level fields (session, user, tags…). Merged server-side across partial flushes. */
  updateTrace(fields: TraceFields): this {
    const a = this.buffer?.attrs;
    if (!a) return this;
    if (fields.name) {
      a.name = fields.name;
      a.nameExplicit = true;
    }
    if (fields.sessionId) a.sessionId = String(fields.sessionId).slice(0, 200);
    if (fields.userId) a.userId = String(fields.userId).slice(0, 200);
    if (fields.requestId) a.requestId = String(fields.requestId).slice(0, 200);
    if (fields.promptVersionId) a.promptVersionId = fields.promptVersionId;
    for (const t of fields.tags ?? []) a.tags.add(String(t).slice(0, 64));
    if (fields.metadata) Object.assign(a.metadata, fields.metadata);
    if (fields.input !== undefined) a.input = fields.input;
    if (fields.output !== undefined) a.output = fields.output;
    return this;
  }

  /** Run `fn` with this span active, so spans created inside become its children. Does not end the span. */
  run<T>(fn: () => T): T {
    return storage.run(this, fn);
  }

  end(endTime: Date = new Date()): void {
    if (this.ended) return;
    this.ended = true;
    this.record.endTime = endTime;
    if (!this.buffer) return;
    try {
      const payload = this.buffer.closed(this.record);
      if (payload) this.client._submit(payload);
    } catch {
      /* never throw */
    }
  }
}

const isPromiseLike = (v: unknown): v is PromiseLike<unknown> =>
  typeof v === "object" && v !== null && typeof (v as { then?: unknown }).then === "function";

const isAsyncIterator = (v: unknown): v is AsyncIterableIterator<unknown> =>
  typeof v === "object" && v !== null && typeof (v as { next?: unknown }).next === "function" && Symbol.asyncIterator in v;

const isSyncIterator = (v: unknown): v is IterableIterator<unknown> =>
  typeof v === "object" &&
  v !== null &&
  typeof (v as { next?: unknown }).next === "function" &&
  Symbol.iterator in v &&
  Object.prototype.toString.call(v) === "[object Generator]";

export interface ObserveOptions extends Omit<SpanOptions, "parent" | "input"> {
  name?: string;
  /** Record the function's arguments as the span input (default true). */
  captureInput?: boolean;
  /** Record the return value as the span output (default true). For generators, the yielded items. */
  captureOutput?: boolean;
}

export class LLMInsight {
  readonly host: string;
  readonly environment: string;
  readonly release: string | undefined;
  readonly sampleRate: number;
  readonly captureContent: boolean;
  private readonly redact: ((value: unknown) => unknown) | undefined;
  private transport: Transport | null = null;
  private isShutdown = false;
  private readonly logger: Logger;

  constructor(options: LLMInsightOptions = {}) {
    const env = typeof process !== "undefined" ? process.env : {};
    const apiKey = options.apiKey ?? env.LLMINSIGHT_API_KEY;
    this.host = (options.host ?? env.LLMINSIGHT_HOST ?? DEFAULT_HOST).replace(/\/+$/, "");
    this.environment = options.environment ?? env.LLMINSIGHT_ENVIRONMENT ?? "production";
    this.release = options.release ?? env.LLMINSIGHT_RELEASE;
    const rate = options.sampleRate ?? (env.LLMINSIGHT_SAMPLE_RATE ? Number(env.LLMINSIGHT_SAMPLE_RATE) : 1);
    this.sampleRate = Number.isFinite(rate) ? Math.min(1, Math.max(0, rate)) : 1;
    this.captureContent = options.captureContent ?? true;
    this.redact = options.redact;
    this.logger = options.logger ?? consoleLogger;
    const envEnabled = env.LLMINSIGHT_ENABLED;
    const wanted = options.enabled ?? (envEnabled === undefined ? true : ["1", "true", "yes", "on"].includes(envEnabled.trim().toLowerCase()));
    if (wanted && options.transport) {
      this.transport = options.transport;
    } else if (wanted && apiKey) {
      this.transport = new HttpTransport(this.host, apiKey, {
        flushAt: options.flushAt,
        flushIntervalMs: options.flushIntervalMs,
        maxQueueSize: options.maxQueueSize,
        timeoutMs: options.timeoutMs,
        maxRetries: options.maxRetries,
        fetch: options.fetch,
        logger: this.logger,
      });
    } else if (wanted) {
      this.logger.warn("llminsight: no API key configured (LLMINSIGHT_API_KEY); tracing is disabled");
    }
    registerClient(this);
  }

  get enabled(): boolean {
    return this.transport !== null && !this.isShutdown;
  }

  stats(): Partial<TransportStats> {
    const t = this.transport as { stats?: TransportStats } | null;
    return t?.stats ? { ...t.stats } : {};
  }

  private sampled(traceId: string): boolean {
    if (this.sampleRate >= 1) return true;
    if (this.sampleRate <= 0) return false;
    const bucket = parseInt(createHash("sha256").update(traceId).digest("hex").slice(0, 8), 16) / 0xffffffff;
    return bucket < this.sampleRate;
  }

  /** Create and start a span. It is not made active; use `span.run(fn)`, `withSpan` or `observe` for that. */
  startSpan(name: string, options: SpanOptions = {}): Span {
    const parent = options.parent === undefined ? currentSpan() : options.parent;
    const record: SpanRecord = {
      spanId: newSpanId(),
      traceId: "",
      parentSpanId: null,
      name: String(name || "span").slice(0, 300),
      type: options.type ?? "custom",
      startTime: new Date(),
      endTime: null,
      status: "ok",
      metadata: { ...(options.metadata ?? {}) },
    };
    if (options.input !== undefined) record.input = options.input;
    if (options.model) record.model = options.model;
    if (options.provider) record.provider = options.provider;

    let buffer: TraceBuffer | null;
    if (parent) {
      record.traceId = parent.traceId;
      record.parentSpanId = parent.spanId;
      buffer = parent.buffer; // children inherit the parent's sampling decision
    } else {
      record.traceId = options.traceId ?? newTraceId();
      record.parentSpanId = options.parentSpanId ?? null;
      buffer = null;
      if (this.enabled && this.sampled(record.traceId)) {
        const metadata: Record<string, unknown> = {};
        if (this.release) metadata.release = this.release;
        buffer = new TraceBuffer(record.traceId, {
          name: record.name, nameExplicit: false, environment: this.environment, tags: new Set(), metadata,
        });
        buffer.rootSpanId = record.spanId;
      }
    }
    if (!this.enabled) buffer = null;
    buffer?.opened();
    return new Span(this, record, buffer);
  }

  /**
   * Run `fn` inside a new span (active for everything `fn` calls) and end it when `fn` finishes, including
   * async functions and returned promises. Exceptions are recorded on the span and rethrown unchanged.
   */
  withSpan<T>(name: string, options: SpanOptions, fn: (span: Span) => T): T {
    const span = this.startSpan(name, options);
    return runInSpan(span, () => fn(span), { captureOutput: false });
  }

  /** Start a new trace (root span, type "agent" by default) regardless of any active span. */
  trace<T>(name: string, fn: (span: Span) => T, options: SpanOptions & TraceFields = {}): T {
    const { name: traceName, sessionId, userId, requestId, tags, metadata, promptVersionId, ...spanOpts } = options;
    const span = this.startSpan(name, { type: "agent", ...spanOpts, parent: null });
    span.updateTrace({ name: traceName, sessionId, userId, requestId, tags, promptVersionId });
    if (metadata) span.updateTrace({ metadata });
    return runInSpan(span, () => fn(span), { captureOutput: false });
  }

  /** Run `fn` in a child span of the active span (or a new trace). */
  span<T>(name: string, fn: (span: Span) => T, options: SpanOptions = {}): T {
    return this.withSpan(name, options, fn);
  }

  /**
   * Wrap a function so every call is recorded as a span. Works with sync and async functions, and with
   * (async) generator functions: the span stays open until the generator is exhausted or closed.
   */
  observe<A extends unknown[], R>(fn: (...args: A) => R, options: ObserveOptions = {}): (...args: A) => R {
    return makeObserved(() => this, fn, options);
  }

  /** Set fields on the trace of the active span. */
  updateCurrentTrace(fields: TraceFields): void {
    currentSpan()?.updateTrace(fields);
  }

  /** @internal */
  _submit(payload: WireTrace): void {
    const t = this.transport;
    if (!t || this.isShutdown) return;
    try {
      t.enqueue(this.prepare(payload));
    } catch {
      /* never throw */
    }
  }

  private prepare(payload: WireTrace): WireTrace {
    const scrub = (value: unknown): unknown => {
      if (!this.redact) return value;
      try {
        return toJsonable(this.redact(value));
      } catch {
        return "[redaction failed]"; // a failing redactor must not leak data
      }
    };
    for (const item of [payload as unknown as Record<string, unknown>, ...(payload.spans as unknown as Record<string, unknown>[])]) {
      for (const key of ["input", "output"]) {
        if (key in item) {
          if (!this.captureContent) delete item[key];
          else item[key] = scrub(item[key]);
        }
      }
      if (item.metadata && Object.keys(item.metadata as object).length) item.metadata = scrub(item.metadata);
    }
    return payload;
  }

  /** Send everything recorded so far. Call before a short-lived process (or serverless invocation) ends. */
  async flush(timeoutMs = 10_000): Promise<boolean> {
    if (!this.transport) return true;
    try {
      return await this.transport.flush(timeoutMs);
    } catch {
      return false;
    }
  }

  async shutdown(timeoutMs = 10_000): Promise<void> {
    if (this.isShutdown) return;
    this.isShutdown = true;
    unregisterClient(this);
    try {
      await this.transport?.shutdown(timeoutMs);
    } catch {
      /* never throw */
    }
  }
}

/** @internal Wrap `fn`; the client is resolved on every call, so wrapping before `init()` works. */
export function makeObserved<A extends unknown[], R>(
  resolve: () => LLMInsight,
  fn: (...args: A) => R,
  options: ObserveOptions = {},
): (...args: A) => R {
  const name = options.name ?? (fn.name || "anonymous");
  const { captureInput = true, captureOutput = true, ...spanOpts } = options;
  const wrapped = function (this: unknown, ...args: A): R {
    let span: Span;
    try {
      span = resolve().startSpan(name, { ...spanOpts, input: captureInput ? argsToInput(args) : undefined });
    } catch {
      return fn.apply(this, args);
    }
    return runInSpan(span, () => fn.apply(this, args), { captureOutput });
  };
  Object.defineProperty(wrapped, "name", { value: fn.name || name });
  return wrapped;
}

function argsToInput(args: unknown[]): unknown {
  if (args.length === 0) return undefined;
  if (args.length === 1) return args[0];
  return { args };
}

/** Run `fn` with `span` active and end the span when the result settles. */
function runInSpan<T>(span: Span, fn: () => T, opts: { captureOutput: boolean }): T {
  let result: T;
  try {
    result = storage.run(span, fn);
  } catch (err) {
    span.recordException(err);
    span.end();
    throw err;
  }
  try {
    if (isPromiseLike(result)) {
      return Promise.resolve(result).then(
        (value) => {
          if (opts.captureOutput) span.setOutput(value);
          span.end();
          return value;
        },
        (err: unknown) => {
          span.recordException(err);
          span.end();
          throw err;
        },
      ) as T;
    }
    if (isAsyncIterator(result)) return wrapAsyncIterator(span, result, opts.captureOutput) as T;
    if (isSyncIterator(result)) return wrapSyncIterator(span, result, opts.captureOutput) as T;
    if (opts.captureOutput) span.setOutput(result);
  } catch {
    /* observation must never break the caller */
  }
  span.end();
  return result;
}

const MAX_RECORDED_ITEMS = 1000;

async function* wrapAsyncIterator<T>(span: Span, it: AsyncIterableIterator<T>, capture: boolean): AsyncGenerator<T> {
  const items: T[] = [];
  try {
    while (true) {
      const step = await storage.run(span, () => it.next());
      if (step.done) break;
      if (items.length === 0) span.markFirstToken();
      if (capture && items.length < MAX_RECORDED_ITEMS) items.push(step.value);
      yield step.value;
    }
  } catch (err) {
    span.recordException(err);
    throw err;
  } finally {
    if (capture) span.setOutput(items);
    await it.return?.();
    span.end();
  }
}

function* wrapSyncIterator<T>(span: Span, it: IterableIterator<T>, capture: boolean): Generator<T> {
  const items: T[] = [];
  try {
    while (true) {
      const step = storage.run(span, () => it.next());
      if (step.done) break;
      if (capture && items.length < MAX_RECORDED_ITEMS) items.push(step.value);
      yield step.value;
    }
  } catch (err) {
    span.recordException(err);
    throw err;
  } finally {
    if (capture) span.setOutput(items);
    it.return?.();
    span.end();
  }
}

// ── process lifecycle: flush on exit ───────────────────────────────────────

const clients = new Set<LLMInsight>();
let hooked = false;
let exiting = false;

function registerClient(c: LLMInsight): void {
  clients.add(c);
  if (hooked || typeof process === "undefined" || typeof process.once !== "function") return;
  hooked = true;
  // beforeExit fires when the event loop empties; async work here keeps the process alive until delivery ends.
  process.on("beforeExit", () => {
    if (exiting) return;
    exiting = true;
    void Promise.all([...clients].map((client) => client.shutdown(5_000)));
  });
}

function unregisterClient(c: LLMInsight): void {
  clients.delete(c);
}

// ── module-level default client ────────────────────────────────────────────

let defaultClient: LLMInsight | null = null;

/** Configure the default client used by `observe`, `trace`, `span` and the integrations. */
export function init(options: LLMInsightOptions = {}): LLMInsight {
  const previous = defaultClient;
  defaultClient = new LLMInsight(options);
  if (previous) void previous.shutdown(5_000);
  return defaultClient;
}

/** The default client; created lazily from environment variables on first use. */
export function getClient(): LLMInsight {
  if (!defaultClient) defaultClient = new LLMInsight();
  return defaultClient;
}

/** @internal (tests) */
export function _setDefaultClient(client: LLMInsight | null): void {
  defaultClient = client;
}
