"use client";

import { motion, useReducedMotion } from "motion/react";
import Link from "next/link";

import { Logo } from "@/components/logo";
import { buttonVariants } from "@/components/ui/button";
import { cn, spanColor } from "@/lib/utils";

/**
 * An illustrative trace (not live data): a support agent that retrieves context, calls a tool and answers.
 * Times are in milliseconds from the start of the trace.
 */
const TOTAL = 1840;
const SPANS: { name: string; type: string; depth: number; start: number; end: number; ttft?: number; error?: boolean; meta: string }[] = [
  { name: "support-agent", type: "agent", depth: 0, start: 0, end: 1840, meta: "1.84 s" },
  { name: "retrieve-context", type: "retrieval", depth: 1, start: 20, end: 330, meta: "4 docs" },
  { name: "embed-query", type: "embedding", depth: 2, start: 25, end: 110, meta: "8 tok" },
  { name: "vector-search", type: "database", depth: 2, start: 115, end: 320, meta: "top_k=4" },
  { name: "plan", type: "llm", depth: 1, start: 345, end: 720, ttft: 190, meta: "412 → 38 tok" },
  { name: "lookup_order", type: "tool", depth: 1, start: 730, end: 985, error: true, meta: "timeout, retried" },
  { name: "lookup_order", type: "tool", depth: 1, start: 990, end: 1110, meta: "200 OK" },
  { name: "answer", type: "llm", depth: 1, start: 1120, end: 1800, ttft: 240, meta: "1,206 → 164 tok" },
];

function HeroWaterfall() {
  const reduce = useReducedMotion();
  return (
    <figure className="rounded-xl border border-line bg-panel shadow-[var(--shadow-pop)]">
      <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2.5">
        <div className="min-w-0">
          <div className="truncate text-sm font-medium">support-agent</div>
          <div className="text-xs text-subtle">8 spans · 2 model calls · 1 failed tool call</div>
        </div>
        <span className="shrink-0 rounded bg-sunken px-1.5 py-0.5 text-2xs whitespace-nowrap text-muted">Example trace</span>
      </div>
      <div className="relative px-4 py-3" role="img" aria-label="Example trace waterfall: an agent span containing retrieval, an LLM planning call, a failed and a retried tool call, and a final LLM answer.">
        <div className="pointer-events-none absolute inset-y-3 right-4 left-[38%] grid grid-cols-4" aria-hidden>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="border-l border-line/60" />
          ))}
        </div>
        <ul className="relative space-y-1">
          {SPANS.map((s, i) => {
            const left = (s.start / TOTAL) * 100;
            const width = Math.max(((s.end - s.start) / TOTAL) * 100, 0.8);
            return (
              <li key={i} className="grid grid-cols-[38%_1fr] items-center gap-0 text-xs">
                <div className="flex min-w-0 items-center gap-1.5 pr-3" style={{ paddingLeft: s.depth * 14 }}>
                  <span className="size-2 shrink-0 rounded-sm" style={{ background: spanColor(s.type) }} />
                  <span className={cn("truncate font-mono", s.error ? "text-crit" : "text-fg")}>{s.name}</span>
                </div>
                <div className="relative h-5">
                  <motion.div
                    className={cn("absolute top-1 h-3 origin-left rounded-[3px]", s.error && "ring-1 ring-crit ring-offset-1 ring-offset-panel")}
                    style={{ left: `${left}%`, width: `${width}%`, background: spanColor(s.type) }}
                    initial={reduce ? false : { scaleX: 0, opacity: 0.4 }}
                    animate={{ scaleX: 1, opacity: 1 }}
                    transition={{ delay: 0.25 + (s.start / TOTAL) * 1.1, duration: 0.45 * Math.max(0.35, (s.end - s.start) / TOTAL) + 0.12, ease: [0.2, 0.7, 0.2, 1] }}
                  />
                  {s.ttft && (
                    <span
                      className="absolute top-0.5 h-4 w-px bg-fg"
                      style={{ left: `${((s.start + s.ttft) / TOTAL) * 100}%` }}
                      title="first token"
                      aria-hidden
                    />
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      </div>
      <div className="grid grid-cols-3 border-t border-line text-xs">
        {[
          ["Latency", "1.84 s"],
          ["Tokens", "1,618 → 202"],
          ["Answer first token", "240 ms"],
        ].map(([k, v]) => (
          <div key={k} className="border-r border-line px-4 py-2 last:border-r-0">
            <div className="text-subtle">{k}</div>
            <div className="font-mono text-fg">{v}</div>
          </div>
        ))}
      </div>
      <figcaption className="sr-only">Illustration of a trace as it appears in the trace inspector. Values are an example, not live data.</figcaption>
    </figure>
  );
}

const PILLARS = [
  {
    title: "Trace",
    body: "Nested spans for every agent step, retrieval, tool and model call, with inputs, outputs, tokens, cost, time to first token and errors. Ingest with the Python SDK, OpenAI/Anthropic/LangChain auto-instrumentation, or plain REST.",
    detail: "@observe · with llminsight.trace() · POST /api/v1/traces",
  },
  {
    title: "Evaluate",
    body: "Run versioned prompts against versioned datasets across several models. Score with exact match, semantic similarity, JSON schema, groundedness, LLM-as-judge or your own Python evaluators, then compare runs side by side.",
    detail: "21 built-in metrics + LLM-as-judge · baselines · per-record diffs",
  },
  {
    title: "Catch regressions",
    body: "Pin a baseline, re-run an experiment after a prompt or model change, and see which metrics and which records got worse. Alert rules watch production latency, error rate, cost and quality.",
    detail: "Threshold alerts · webhooks · regression reports",
  },
];

export default function Home() {
  return (
    <div className="min-h-dvh bg-bg text-fg">
      <header className="mx-auto flex h-16 max-w-6xl items-center justify-between px-6">
        <Link href="/" className="flex items-center gap-2 text-sm font-semibold">
          <Logo className="size-6" />
          LLMInsight
        </Link>
        <nav className="flex items-center gap-2" aria-label="Account">
          <Link href="/login" className={buttonVariants({ variant: "ghost" })}>
            Sign in
          </Link>
          <Link href="/register" className={buttonVariants({ variant: "primary" })}>
            Create account
          </Link>
        </nav>
      </header>

      <main>
        <section className="mx-auto grid max-w-6xl items-center gap-12 px-6 pt-12 pb-20 lg:grid-cols-[1fr_1.15fr] lg:pt-20">
          <div>
            <h1 className="text-4xl leading-[1.08] font-semibold tracking-tight text-balance sm:text-5xl">
              See every step your LLM application takes.
            </h1>
            <p className="mt-5 max-w-[34rem] text-lg leading-relaxed text-muted">
              LLMInsight records each request as a trace you can open, measures prompt and model changes against your own datasets, and tells you when
              quality, latency or cost drifts. Self-hosted, and usable offline with a built-in mock model.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link href="/register" className={buttonVariants({ variant: "primary", size: "lg" })}>
                Create an account
              </Link>
              <Link href="/login" className={buttonVariants({ variant: "secondary", size: "lg" })}>
                Sign in to the demo
              </Link>
            </div>
            <p className="mt-4 text-sm text-subtle">
              The demo workspace is seeded locally with <span className="font-mono text-muted">python -m app.seed</span>. All of its data is synthetic and labelled as such.
            </p>
          </div>
          <HeroWaterfall />
        </section>

        <section className="border-t border-line bg-panel/40">
          <div className="mx-auto grid max-w-6xl gap-10 px-6 py-16 md:grid-cols-3">
            {PILLARS.map((p) => (
              <div key={p.title}>
                <h2 className="text-lg font-semibold">{p.title}</h2>
                <p className="mt-2 leading-relaxed text-muted">{p.body}</p>
                <p className="mt-3 font-mono text-xs text-subtle">{p.detail}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="mx-auto grid max-w-6xl gap-10 px-6 py-16 lg:grid-cols-[1fr_1.2fr]">
          <div>
            <h2 className="text-2xl font-semibold tracking-tight">Instrument an app in a few lines</h2>
            <p className="mt-3 max-w-[32rem] leading-relaxed text-muted">
              Create an ingest key under Settings → API keys. The SDK batches in the background, retries with backoff and never raises into your code; if
              the server is down your application keeps working.
            </p>
            <ul className="mt-6 space-y-2 text-sm text-muted">
              <li>Payload redaction runs on the server before anything is stored.</li>
              <li>Provider keys are encrypted at rest and never returned to the browser.</li>
              <li>Runs on SQLite with no other services, or PostgreSQL and Redis in production.</li>
            </ul>
          </div>
          <pre className="overflow-x-auto rounded-xl border border-line bg-sunken p-5 font-mono text-[13px] leading-relaxed text-muted">
            <code>
              <span className="text-subtle"># pip install -e ./llminsight-sdk[openai]</span>
              {"\n"}
              <span className="text-fg">import</span> llminsight{"\n"}
              <span className="text-fg">from</span> llminsight.integrations.openai <span className="text-fg">import</span> instrument_openai{"\n"}
              <span className="text-fg">from</span> openai <span className="text-fg">import</span> OpenAI{"\n\n"}
              llminsight.init(api_key=<span className="text-accent">&quot;lli_…&quot;</span>, environment=<span className="text-accent">&quot;production&quot;</span>){"\n"}
              client = instrument_openai(OpenAI()){"\n\n"}
              <span className="text-fg">@llminsight.observe</span>(type=<span className="text-accent">&quot;agent&quot;</span>){"\n"}
              <span className="text-fg">def</span> answer(question: str) -&gt; str:{"\n"}
              {"    "}docs = retrieve(question){"\n"}
              {"    "}reply = client.chat.completions.create(...){"\n"}
              {"    "}<span className="text-fg">return</span> reply.choices[0].message.content
            </code>
          </pre>
        </section>
      </main>

      <footer className="border-t border-line">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-6 text-sm text-subtle">
          <span className="flex items-center gap-2">
            <Logo className="size-4" /> LLMInsight
          </span>
          <span>FastAPI · Next.js · PostgreSQL</span>
        </div>
      </footer>
    </div>
  );
}
