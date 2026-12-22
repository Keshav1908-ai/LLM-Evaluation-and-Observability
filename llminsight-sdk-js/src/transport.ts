/**
 * Non-blocking delivery of trace payloads.
 *
 * - `enqueue` is synchronous and O(1); it never performs I/O.
 * - Payloads are batched by count (`flushAt`) or time (`flushIntervalMs`) and POSTed to `/api/v1/traces/batch`.
 * - Network errors, 429 and 5xx are retried with exponential backoff and jitter, honouring `Retry-After`.
 *   A 413 splits the batch in half. Other 4xx responses are dropped (and logged without the API key).
 * - The buffer is bounded: when full, the oldest payload is dropped and counted.
 * - The flush timer is `unref`'d, so the SDK never keeps a process alive on its own.
 */

import type { WireTrace } from "./schemas.js";
import { VERSION } from "./version.js";

export const INGEST_PATH = "/api/v1/traces/batch";
export const SERVER_MAX_BATCH = 500;

export interface Transport {
  enqueue(payload: WireTrace): void;
  flush(timeoutMs?: number): Promise<boolean>;
  shutdown(timeoutMs?: number): Promise<void>;
}

export interface TransportStats {
  enqueued: number;
  sentTraces: number;
  sentBatches: number;
  droppedOverflow: number;
  droppedRejected: number;
  droppedFailed: number;
  retries: number;
}

export type FetchLike = (url: string, init: { method: string; headers: Record<string, string>; body: string; signal?: AbortSignal }) => Promise<{
  status: number;
  headers: { get(name: string): string | null };
  text(): Promise<string>;
}>;

export interface HttpTransportOptions {
  flushAt?: number;
  flushIntervalMs?: number;
  maxQueueSize?: number;
  timeoutMs?: number;
  maxRetries?: number;
  maxBackoffMs?: number;
  fetch?: FetchLike;
  logger?: Logger;
}

export interface Logger {
  warn(message: string): void;
  debug?(message: string): void;
}

class PermanentError extends Error {}

const sleep = (ms: number) =>
  new Promise<void>((resolve) => {
    const t = setTimeout(resolve, ms);
    t.unref?.();
  });

export class HttpTransport implements Transport {
  readonly url: string;
  readonly stats: TransportStats = {
    enqueued: 0, sentTraces: 0, sentBatches: 0, droppedOverflow: 0, droppedRejected: 0, droppedFailed: 0, retries: 0,
  };
  private readonly headers: Record<string, string>;
  private readonly flushAt: number;
  private readonly maxQueueSize: number;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly maxBackoffMs: number;
  private readonly fetchImpl: FetchLike;
  private readonly logger: Logger;
  private queue: WireTrace[] = [];
  private inFlight = 0;
  private pump: Promise<void> | null = null;
  private timer: ReturnType<typeof setInterval>;
  private closing = false;
  private deadline: number | null = null;
  private idleWaiters: Array<() => void> = [];

  constructor(host: string, apiKey: string, options: HttpTransportOptions = {}) {
    this.url = host.replace(/\/+$/, "") + INGEST_PATH;
    this.headers = {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
      "User-Agent": `llminsight-sdk-js/${VERSION}`,
    };
    this.flushAt = Math.max(1, Math.min(options.flushAt ?? 50, SERVER_MAX_BATCH));
    this.maxQueueSize = Math.max(1, options.maxQueueSize ?? 10_000);
    this.timeoutMs = options.timeoutMs ?? 10_000;
    this.maxRetries = Math.max(0, options.maxRetries ?? 5);
    this.maxBackoffMs = options.maxBackoffMs ?? 30_000;
    this.logger = options.logger ?? consoleLogger;
    const f = options.fetch ?? (globalThis.fetch as unknown as FetchLike | undefined);
    if (!f) throw new Error("llminsight: global fetch is unavailable (Node 18+ required) and no fetch option was given");
    this.fetchImpl = f;
    this.timer = setInterval(() => this.kick(), Math.max(50, options.flushIntervalMs ?? 1000));
    this.timer.unref?.();
  }

  enqueue(payload: WireTrace): void {
    if (this.closing) {
      this.stats.droppedFailed++;
      return;
    }
    if (this.queue.length >= this.maxQueueSize) {
      this.queue.shift();
      this.stats.droppedOverflow++;
      const n = this.stats.droppedOverflow;
      if (n === 1 || n === 100 || n === 10_000 || n % 100_000 === 0) {
        this.logger.warn(`llminsight: buffer full (${this.maxQueueSize}), dropped ${n} oldest traces so far`);
      }
    }
    this.queue.push(payload);
    this.stats.enqueued++;
    if (this.queue.length >= this.flushAt) this.kick();
  }

  /** Resolve once everything enqueued so far is delivered or dropped. Resolves `false` on timeout. */
  async flush(timeoutMs = 10_000): Promise<boolean> {
    this.kick();
    if (this.idle()) return true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const done = new Promise<boolean>((resolve) => this.idleWaiters.push(() => resolve(true)));
    const timeout = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    try {
      return await Promise.race([done, timeout]);
    } finally {
      clearTimeout(timer);
    }
  }

  async shutdown(timeoutMs = 10_000): Promise<void> {
    if (this.closing) return;
    this.deadline = Date.now() + timeoutMs;
    await this.flush(timeoutMs);
    this.closing = true;
    clearInterval(this.timer);
    if (this.queue.length) {
      this.stats.droppedFailed += this.queue.length;
      this.queue = [];
    }
  }

  private idle(): boolean {
    return this.queue.length === 0 && this.inFlight === 0;
  }

  /** Start the sender unless it is already running. Called on a full batch, on every interval tick and on flush. */
  private kick(): void {
    if (this.pump || !this.queue.length) return;
    this.pump = this.drain().finally(() => {
      this.pump = null;
      if (this.queue.length) this.kick();
      else if (this.idle()) this.notifyIdle();
    });
  }

  private notifyIdle(): void {
    const waiters = this.idleWaiters;
    this.idleWaiters = [];
    for (const w of waiters) w();
  }

  private async drain(): Promise<void> {
    while (this.queue.length) {
      const batch = this.queue.splice(0, this.flushAt);
      this.inFlight += batch.length;
      try {
        await this.sendWithRetries(batch);
        this.stats.sentTraces += batch.length;
        this.stats.sentBatches++;
      } catch (err) {
        if (err instanceof PermanentError) this.stats.droppedRejected += batch.length;
        else this.stats.droppedFailed += batch.length;
      } finally {
        this.inFlight -= batch.length;
      }
    }
  }

  private async post(body: string): Promise<{ status: number; retryAfter: number | null; message: string }> {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), this.timeoutMs);
    t.unref?.();
    try {
      const res = await this.fetchImpl(this.url, { method: "POST", headers: this.headers, body, signal: ctrl.signal });
      let message = "";
      if (res.status >= 300) {
        const text = await res.text().catch(() => "");
        try {
          message = String(JSON.parse(text)?.error?.message ?? "").slice(0, 300);
        } catch {
          message = text.slice(0, 300);
        }
      }
      return { status: res.status, retryAfter: parseRetryAfter(res.headers.get("retry-after")), message };
    } finally {
      clearTimeout(t);
    }
  }

  private async sendWithRetries(batch: WireTrace[]): Promise<void> {
    const body = JSON.stringify({ traces: batch });
    for (let attempt = 0; ; attempt++) {
      let failure: string;
      let retryAfter: number | null = null;
      try {
        const res = await this.post(body);
        if (res.status < 300) return;
        if (res.status === 413 && batch.length > 1) {
          const mid = Math.floor(batch.length / 2);
          await this.sendWithRetries(batch.slice(0, mid));
          await this.sendWithRetries(batch.slice(mid));
          return;
        }
        if (res.status !== 429 && res.status < 500) {
          this.logger.warn(`llminsight: ingestion rejected ${batch.length} traces (HTTP ${res.status}): ${res.message}`);
          throw new PermanentError(String(res.status));
        }
        retryAfter = res.retryAfter;
        failure = `HTTP ${res.status}`;
      } catch (err) {
        if (err instanceof PermanentError) throw err;
        failure = err instanceof Error ? err.name : "error";
      }
      if (attempt >= this.maxRetries) {
        this.logger.warn(`llminsight: giving up on ${batch.length} traces after ${attempt + 1} attempts (${failure})`);
        throw new Error(failure);
      }
      let delay = retryAfter ?? Math.min(this.maxBackoffMs, 500 * 2 ** attempt);
      delay *= 0.8 + Math.random() * 0.4;
      if (this.deadline !== null && Date.now() + delay > this.deadline) throw new Error("shutdown deadline reached");
      this.stats.retries++;
      await sleep(delay);
    }
  }
}

/** Collects payloads in memory. Useful in tests: `new LLMInsight({ transport: new MemoryTransport() })`. */
export class MemoryTransport implements Transport {
  readonly payloads: WireTrace[] = [];

  enqueue(payload: WireTrace): void {
    this.payloads.push(payload);
  }

  async flush(): Promise<boolean> {
    return true;
  }

  async shutdown(): Promise<void> {}

  get spans() {
    return this.payloads.flatMap((p) => p.spans);
  }
}

function parseRetryAfter(value: string | null): number | null {
  if (!value) return null;
  const seconds = Number(value);
  if (!Number.isFinite(seconds)) return null;
  return Math.max(0, Math.min(seconds, 60)) * 1000;
}

export const consoleLogger: Logger = {
  warn: (m) => console.warn(m),
};
