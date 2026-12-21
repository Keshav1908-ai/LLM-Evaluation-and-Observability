"use client";

import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import { BarList, ChartFrame, Histogram, TimeBars, TimeLines, type SeriesDef } from "@/components/charts";
import { EmptyState, ErrorState, Mono, PageHeader, SimulatedBadge, toastError } from "@/components/common";
import { DataTable, type Column } from "@/components/data-table";
import { StatStrip } from "@/components/stat-strip";
import { Button } from "@/components/ui/button";
import { Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/overlays";
import { Badge, Panel, PanelHeader, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { downloadFile, get } from "@/lib/api/client";
import type { Breakdown, CostAnalytics, ErrorAnalytics, LatencyAnalytics, ModelRow, QualityAnalytics, RequestAnalytics, TokenAnalytics } from "@/lib/api/types";
import { bucketLabel, compact, date, dateTime, metricLabel, ms, num, pct, score, usd } from "@/lib/format";
import { SERIES } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

const TABS = ["requests", "latency", "tokens", "cost", "errors", "models", "quality"] as const;
type Tab = (typeof TABS)[number];

export default function AnalyticsPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <Analytics />
    </React.Suspense>
  );
}

function Analytics() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { scope } = useWorkspace();
  const tab = (TABS as readonly string[]).includes(params.get("tab") ?? "") ? (params.get("tab") as Tab) : "requests";

  const setTab = (t: string) => router.replace(`${pathname}?tab=${t}`, { scroll: false });

  return (
    <>
      <PageHeader
        title="Analytics"
        description="Traffic, latency, token usage, estimated spend, failures and quality for the selected range and environment."
        actions={
          <Menu>
            <MenuTrigger asChild>
              <Button variant="secondary">
                <Download /> Report
              </Button>
            </MenuTrigger>
            <MenuContent align="end">
              {(["md", "json", "csv"] as const).map((f) => (
                <MenuItem
                  key={f}
                  onSelect={() => downloadFile("/analytics/report", { ...scope, format: f }, `llminsight-report.${f}`).catch((e) => toastError(e, "Report download failed"))}
                >
                  {f === "md" ? "Markdown summary" : f === "json" ? "JSON (full)" : "CSV (per model)"}
                </MenuItem>
              ))}
            </MenuContent>
          </Menu>
        }
      />
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="overflow-x-auto">
          {TABS.map((t) => (
            <TabsTrigger key={t} value={t} className="capitalize">
              {t}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="requests">{tab === "requests" && <RequestsTab />}</TabsContent>
        <TabsContent value="latency">{tab === "latency" && <LatencyTab />}</TabsContent>
        <TabsContent value="tokens">{tab === "tokens" && <TokensTab />}</TabsContent>
        <TabsContent value="cost">{tab === "cost" && <CostTab />}</TabsContent>
        <TabsContent value="errors">{tab === "errors" && <ErrorsTab />}</TabsContent>
        <TabsContent value="models">{tab === "models" && <ModelsTab />}</TabsContent>
        <TabsContent value="quality">{tab === "quality" && <QualityTab />}</TabsContent>
      </Tabs>
    </>
  );
}

function useAnalytics<T>(path: string) {
  const { scope } = useWorkspace();
  return useQuery({ queryKey: useProjectKey("analytics", path, scope), queryFn: () => get<T>(`/analytics/${path}`, scope) });
}

function Loading() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-16" />
      <div className="grid gap-4 xl:grid-cols-2">
        <Skeleton className="h-[290px]" />
        <Skeleton className="h-[290px]" />
      </div>
    </div>
  );
}

type Q = { isLoading: boolean; isError: boolean; error: unknown; refetch: () => unknown; data?: unknown };
function Gate({ q, children }: { q: Q; children: () => React.ReactNode }) {
  if (q.isLoading) return <Loading />;
  if (q.isError || !q.data)
    return (
      <Panel>
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      </Panel>
    );
  return <>{children()}</>;
}

function LineCard(props: { title: string; description?: React.ReactNode; data: object[]; series: SeriesDef[]; format: (v: number | null | undefined) => string; gran?: string; area?: boolean; bars?: boolean; stacked?: boolean }) {
  const data = props.data as Record<string, unknown>[];
  const xf = (v: string) => bucketLabel(v, props.gran);
  return (
    <ChartFrame title={props.title} description={props.description} data={data} xKey="bucket" xFormat={xf} format={props.format} series={props.series}>
      {props.bars ? (
        <TimeBars data={data} xKey="bucket" xFormat={xf} format={props.format} series={props.series} stacked={props.stacked} />
      ) : (
        <TimeLines data={data} xKey="bucket" xFormat={xf} format={props.format} series={props.series} area={props.area} />
      )}
    </ChartFrame>
  );
}

function BreakdownPanel({ title, description, rows, value, format, secondary, link }: { title: string; description?: string; rows: Breakdown[]; value: (b: Breakdown) => number; format: (v: number) => string; secondary?: (b: Breakdown) => React.ReactNode; link?: (key: string) => string }) {
  const router = useRouter();
  return (
    <Panel>
      <PanelHeader title={title} description={description} />
      <div className="p-4">
        <BarList
          rows={rows.slice(0, 10).map((b) => ({ key: b.key, value: value(b) }))}
          format={format}
          secondary={secondary ? (k) => secondary(rows.find((r) => r.key === k)!) : undefined}
          onSelect={link ? (k) => router.push(link(k)) : undefined}
          empty="No data in this window"
        />
      </div>
    </Panel>
  );
}

// ── Requests ────────────────────────────────────────────────────────────────
function RequestsTab() {
  const q = useAnalytics<RequestAnalytics>("requests");
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        const total = d.series.reduce((a, p) => a + p.requests, 0);
        const errors = d.series.reduce((a, p) => a + p.errors, 0);
        return (
          <div className="space-y-4">
            <StatStrip
              className="xl:grid-cols-4"
              stats={[
                { label: "Requests", value: num(total) },
                { label: "Avg per hour", value: num(d.throughput.requests_per_hour, 1) },
                { label: "Avg per minute", value: num(d.throughput.requests_per_minute, 2) },
                { label: "Peak per minute", value: num(d.throughput.peak_rpm, 1), tooltip: "Highest bucket average requests per minute" },
              ]}
            />
            <div className="grid gap-4 xl:grid-cols-2">
              <LineCard
                title="Requests"
                description="Successful and failed traces per bucket"
                gran={d.window.granularity}
                bars
                stacked
                format={compact}
                data={d.series.map((p) => ({ ...p, ok: p.requests - p.errors }))}
                series={[
                  { key: "ok", label: "Successful", color: "var(--s1)" },
                  { key: "errors", label: "Failed", color: "var(--s8)" },
                ]}
              />
              <LineCard
                title="Error rate"
                description={`${num(errors)} failed of ${num(total)}`}
                gran={d.window.granularity}
                format={(v) => pct(v)}
                data={d.series}
                series={[{ key: "error_rate", label: "Error rate", color: "var(--s8)" }]}
              />
              <BreakdownPanel title="By environment" rows={d.by_environment} value={(b) => b.requests} format={num} secondary={(b) => pct(b.request_share, 0)} />
            </div>
          </div>
        );
      }}
    </Gate>
  );
}

// ── Latency ─────────────────────────────────────────────────────────────────
const LATENCY_SERIES: SeriesDef[] = [
  { key: "p50", label: "p50", color: "var(--s1)" },
  { key: "p95", label: "p95", color: "var(--s2)" },
  { key: "p99", label: "p99", color: "var(--s3)" },
];

function LatencyTab() {
  const q = useAnalytics<LatencyAnalytics>("latency");
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        return (
          <div className="space-y-4">
            <StatStrip
              className="xl:grid-cols-5"
              stats={["avg", "p50", "p90", "p95", "p99"].map((k) => ({ label: k === "avg" ? "Average" : k, value: ms(d.percentiles[k === "avg" ? "avg_latency_ms" : `latency_${k}_ms`]) }))}
            />
            <div className="grid gap-4 xl:grid-cols-2">
              <LineCard title="Latency percentiles" description="End-to-end trace duration" gran={d.window.granularity} format={ms} data={d.series} series={LATENCY_SERIES} />
              <Panel>
                <PanelHeader title="Duration distribution" description="Number of traces per duration bucket" />
                <div className="p-4">{d.histogram.some((b) => b.count) ? <Histogram data={d.histogram} format={(v) => num(v)} /> : <p className="py-10 text-center text-sm text-subtle">No traces in this window</p>}</div>
              </Panel>
            </div>
            <Panel>
              <PanelHeader title="Slowest operations" description="Spans grouped by name, ranked by total time spent. Fix the top rows first." />
              <DataTable
                dense
                data={d.slow_spans}
                getRowId={(r) => `${r.type}:${r.name}`}
                rowHref={(r) => `/traces?q=${encodeURIComponent(r.name)}`}
                columns={
                  [
                    { accessorKey: "name", header: "Span", cell: ({ row }) => <span className="font-medium">{row.original.name}</span> },
                    { accessorKey: "type", header: "Type" },
                    { accessorKey: "count", header: "Calls", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{num(getValue() as number)}</Mono> },
                    { accessorKey: "avg_ms", header: "Avg", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                    { accessorKey: "p95_ms", header: "p95", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                    { accessorKey: "total_ms", header: "Total time", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                    { accessorKey: "error_rate", header: "Errors", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{pct(getValue() as number)}</Mono> },
                    { accessorKey: "total_cost", header: "Est. cost", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{usd(getValue() as number)}</Mono> },
                  ] as Column<LatencyAnalytics["slow_spans"][number]>[]
                }
              />
            </Panel>
          </div>
        );
      }}
    </Gate>
  );
}

// ── Tokens ──────────────────────────────────────────────────────────────────
function TokensTab() {
  const q = useAnalytics<TokenAnalytics>("tokens");
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        return (
          <div className="space-y-4">
            <StatStrip
              className="xl:grid-cols-3"
              stats={[
                { label: "Total tokens", value: compact(d.totals.total_tokens) },
                { label: "Input", value: compact(d.totals.input_tokens) },
                { label: "Output", value: compact(d.totals.output_tokens), hint: d.totals.input_tokens ? `${num(d.totals.output_tokens / d.totals.input_tokens, 2)} out per input token` : undefined },
              ]}
            />
            <div className="grid gap-4 xl:grid-cols-2">
              <LineCard
                title="Token usage"
                description="Input and output tokens per bucket"
                gran={d.window.granularity}
                bars
                stacked
                format={compact}
                data={d.series}
                series={[
                  { key: "input_tokens", label: "Input", color: "var(--s1)" },
                  { key: "output_tokens", label: "Output", color: "var(--s2)" },
                ]}
              />
              <BreakdownPanel title="By model" rows={d.by_model} value={(b) => b.total_tokens} format={compact} secondary={(b) => `${compact(b.input_tokens)} in · ${compact(b.output_tokens)} out`} />
            </div>
          </div>
        );
      }}
    </Gate>
  );
}

// ── Cost ────────────────────────────────────────────────────────────────────
function CostTab() {
  const q = useAnalytics<CostAnalytics>("cost");
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        const share = (b: Breakdown) => pct(b.cost_share, 0);
        return (
          <div className="space-y-4">
            <p className="rounded-md border border-line bg-panel px-3 py-2 text-xs text-muted">{d.disclaimer}</p>
            <div className="grid gap-4 xl:grid-cols-2">
              <LineCard title="Estimated cost" description={`${usd(d.total)} in this window`} gran={d.window.granularity} area format={usd} data={d.series} series={[{ key: "cost", label: "Cost", color: "var(--s1)" }]} />
              <BreakdownPanel title="By model" rows={d.by_model} value={(b) => b.cost} format={usd} secondary={share} link={(k) => `/traces?model=${encodeURIComponent(k)}`} />
              <BreakdownPanel title="By provider" rows={d.by_provider} value={(b) => b.cost} format={usd} secondary={share} link={(k) => `/traces?provider=${encodeURIComponent(k)}`} />
              <BreakdownPanel title="By environment" rows={d.by_environment} value={(b) => b.cost} format={usd} secondary={share} />
              <BreakdownPanel title="By prompt" description="Spans linked to a managed prompt version" rows={d.by_prompt} value={(b) => b.cost} format={usd} secondary={share} />
              <BreakdownPanel title="By tag" rows={d.by_tag} value={(b) => b.cost} format={usd} secondary={share} link={(k) => `/traces?tag=${encodeURIComponent(k)}`} />
            </div>
          </div>
        );
      }}
    </Gate>
  );
}

// ── Errors ──────────────────────────────────────────────────────────────────
function ErrorsTab() {
  const q = useAnalytics<ErrorAnalytics>("errors");
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        const total = d.by_category.reduce((a, c) => a + c.count, 0);
        return (
          <div className="space-y-4">
            <div className="grid gap-4 xl:grid-cols-2">
              <LineCard
                title="Failed traces"
                gran={d.window.granularity}
                bars
                format={compact}
                data={d.series}
                series={[{ key: "errors", label: "Failed traces", color: "var(--s8)" }]}
              />
              <Panel>
                <PanelHeader title="Failing spans by category" description={`${num(total)} failing spans with error details`} />
                <div className="p-4">
                  <BarList rows={d.by_category.map((c) => ({ key: c.category, value: c.count }))} format={num} secondary={(k) => pct((d.by_category.find((c) => c.category === k)?.count ?? 0) / (total || 1), 0)} empty="No errors in this window" />
                  {d.error_spans_without_details > 0 && (
                    <p className="mt-3 text-xs text-subtle">
                      {d.error_spans_without_details} more span{d.error_spans_without_details === 1 ? " was" : "s were"} marked failed without an error payload and are not categorised.
                    </p>
                  )}
                </div>
              </Panel>
            </div>
            <Panel>
              <PanelHeader title="Top errors" description="Grouped by category and message" />
              {d.top_errors.length ? (
                <DataTable
                  dense
                  data={d.top_errors}
                  getRowId={(r) => `${r.category}:${r.span}:${r.message}`}
                  rowHref={(r) => `/traces?status=error&q=${encodeURIComponent(r.span)}`}
                  columns={
                    [
                      { accessorKey: "count", header: "Count", meta: { align: "right", width: 80 }, cell: ({ getValue }) => <Mono>{num(getValue() as number)}</Mono> },
                      { accessorKey: "category", header: "Category", cell: ({ getValue }) => <Badge tone="crit">{getValue() as string}</Badge> },
                      { accessorKey: "message", header: "Message", cell: ({ getValue }) => <span className="line-clamp-2 max-w-xl">{getValue() as string}</span> },
                      { accessorKey: "span", header: "Span" },
                      { accessorKey: "model", header: "Model", cell: ({ getValue }) => (getValue() as string | null) ?? "—" },
                    ] as Column<ErrorAnalytics["top_errors"][number]>[]
                  }
                />
              ) : (
                <EmptyState title="No errors in this window" description="Spans recorded with an error payload are grouped here." />
              )}
            </Panel>
          </div>
        );
      }}
    </Gate>
  );
}

// ── Models ──────────────────────────────────────────────────────────────────
const HEALTH_TONE: Record<string, "good" | "warn" | "crit"> = { healthy: "good", degraded: "warn", unhealthy: "crit" };

function ModelsTab() {
  const q = useAnalytics<{ models: ModelRow[] }>("models");
  return (
    <Gate q={q}>
      {() => (
        <Panel>
          <PanelHeader
            title="Model performance"
            description="Health is unhealthy at ≥20% errors, degraded at ≥5% errors or p95 above 10 s. Tokens per second covers output tokens over LLM span time."
            actions={
              <Link href="/compare" className="text-xs whitespace-nowrap text-accent hover:underline">
                Compare on a dataset
              </Link>
            }
          />
          {q.data && (q.data as { models: ModelRow[] }).models.length ? (
            <DataTable
              data={(q.data as { models: ModelRow[] }).models}
              getRowId={(r) => `${r.provider}/${r.model}`}
              rowHref={(r) => `/traces?model=${encodeURIComponent(r.model)}`}
              columns={
                [
                  {
                    accessorKey: "model",
                    header: "Model",
                    cell: ({ row }) => (
                      <span>
                        <span className="block font-medium">{row.original.model}</span>
                        <span className="text-xs text-subtle">{row.original.provider}</span>
                      </span>
                    ),
                  },
                  { accessorKey: "health", header: "Health", cell: ({ getValue }) => <Badge tone={HEALTH_TONE[getValue() as string] ?? "neutral"}>{getValue() as string}</Badge> },
                  { accessorKey: "requests", header: "Requests", meta: { align: "right" }, cell: ({ row }) => <Mono>{num(row.original.requests)} <span className="text-subtle">({pct(row.original.share, 0)})</span></Mono> },
                  { accessorKey: "error_rate", header: "Errors", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{pct(getValue() as number)}</Mono> },
                  { accessorKey: "latency_p50_ms", header: "p50", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                  { accessorKey: "latency_p95_ms", header: "p95", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                  { accessorKey: "ttft_p50_ms", header: "TTFT p50", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{ms(getValue() as number)}</Mono> },
                  { accessorKey: "tokens_per_second", header: "Tok/s", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{num(getValue() as number, 1)}</Mono> },
                  { accessorKey: "cost", header: "Est. cost", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{usd(getValue() as number)}</Mono> },
                  { accessorKey: "cost_per_request", header: "Per request", meta: { align: "right" }, cell: ({ getValue }) => <Mono>{usd(getValue() as number)}</Mono> },
                ] as Column<ModelRow>[]
              }
            />
          ) : (
            <EmptyState title="No model calls in this window" description="LLM spans with a model name show up here." />
          )}
        </Panel>
      )}
    </Gate>
  );
}

// ── Quality ─────────────────────────────────────────────────────────────────
function QualityTab() {
  const q = useAnalytics<QualityAnalytics>("quality");
  const [picked, setPicked] = React.useState<string[] | null>(null);
  return (
    <Gate q={q}>
      {() => {
        const d = q.data!;
        // Only 0–1 scores share an axis; latency/cost-style metrics live on the evaluation pages.
        const scores = d.metrics.filter((m) => d.points.every((p) => p[m] == null || (typeof p[m] === "number" && (p[m] as number) >= 0 && (p[m] as number) <= 1))).slice(0, SERIES.length);
        const color = (m: string) => SERIES[scores.indexOf(m)];
        const active = (picked ?? scores.slice(0, 4)).filter((m) => scores.includes(m));
        const series: SeriesDef[] = active.map((m) => ({ key: m, label: metricLabel(m), color: color(m) }));
        const data = d.points.map((p) => ({ ...p, bucket: p.completed_at }));
        const toggle = (m: string) => setPicked(active.includes(m) ? active.filter((x) => x !== m) : [...active, m]);
        return (
          <div className="space-y-4">
            <StatStrip
              className="xl:grid-cols-3"
              stats={[
                { label: "Eval pass rate", value: pct(d.eval_pass_rate), tooltip: d.definition, tag: d.eval_includes_simulated ? <SimulatedBadge /> : undefined },
                { label: "Checks", value: num(d.eval_checks) },
                { label: "Completed runs", value: num(d.eval_runs) },
              ]}
            />
            {d.points.length > 0 && scores.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Metrics shown">
                  <span className="mr-1 text-xs text-subtle">Metrics</span>
                  {scores.map((m) => (
                    <button
                      key={m}
                      type="button"
                      aria-pressed={active.includes(m)}
                      onClick={() => toggle(m)}
                      className="flex h-6 cursor-pointer items-center gap-1.5 rounded border border-line px-2 text-xs text-muted hover:text-fg aria-pressed:border-line-strong aria-pressed:bg-panel-2 aria-pressed:text-fg"
                    >
                      <span className="size-2 rounded-sm" style={{ background: active.includes(m) ? color(m) : "var(--line-strong)" }} aria-hidden />
                      {metricLabel(m)}
                    </button>
                  ))}
                </div>
            )}
            {d.points.length ? (
              <ChartFrame
                title="Average score per evaluation run"
                description="Each point is one completed run, in completion order. Runs only report the metrics they evaluated."
                data={data}
                xKey="bucket"
                xFormat={(v) => dateTime(v)}
                format={score}
                series={series}
              >
                <TimeLines dots data={data} xKey="bucket" xFormat={(v) => dateTime(v)} format={score} series={series} yDomain={[0, 1]} />
              </ChartFrame>
            ) : (
              <Panel>
                <EmptyState
                  title="No completed evaluation runs in this window"
                  description="Run an evaluation on a dataset to track quality over time."
                  action={
                    <Button variant="primary" asChild>
                      <Link href="/evaluations/new">New evaluation</Link>
                    </Button>
                  }
                />
              </Panel>
            )}
            <Panel>
              <PanelHeader title="Regressions" description="Runs whose metrics dropped beyond the experiment's thresholds versus its baseline" />
              {d.regressions.length ? (
                <ul>
                  {d.regressions.map((r) => (
                    <li key={r.run_id} className="border-b border-line last:border-0">
                      <Link href={`/evaluations/${r.run_id}`} className="flex flex-wrap items-center gap-3 px-4 py-2.5 hover:bg-panel-2">
                        <span className="font-medium">{r.run_name}</span>
                        <span className="flex flex-wrap gap-1">
                          {r.metrics.map((m) => (
                            <Badge key={m} tone="crit">
                              {metricLabel(m)}
                            </Badge>
                          ))}
                        </span>
                        <span className="ml-auto text-xs text-subtle">{date(r.completed_at)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="px-4 py-6 text-center text-sm text-subtle">No regressions detected in this window.</p>
              )}
            </Panel>
          </div>
        );
      }}
    </Gate>
  );
}
