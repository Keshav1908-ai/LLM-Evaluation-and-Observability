"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, Download, RotateCcw, Square, Trash2, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { Histogram } from "@/components/charts";
import { EmptyState, ErrorState, LoadingRows, Mono, SimulatedBadge, StatusBadge, toastError } from "@/components/common";
import { JsonView, MessagesView } from "@/components/json-view";
import { useCrumb } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Input, NativeSelect } from "@/components/ui/form";
import { Confirm, Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/overlays";
import { Badge, Checkbox, Panel, PanelHeader, Progress, Skeleton, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { del, downloadFile, get, post } from "@/lib/api/client";
import type { EvalProgress, EvalResult, EvaluationDetail, MetricSummary, Page, RecordComparison, RegressionReport, RunMetricInfo, VariantInfo, VariantSummary } from "@/lib/api/types";
import { compact, dateTime, inputPreview, metricLabel, ms, num, pct, score, signed, usd } from "@/lib/format";
import { cn, SERIES } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

const ACTIVE = ["queued", "running"];

export default function EvaluationPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <EvaluationView />
    </React.Suspense>
  );
}

function EvaluationView() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const { can } = useWorkspace();
  const key = useProjectKey("evaluation", id);
  const run = useQuery({ queryKey: key, queryFn: () => get<EvaluationDetail>(`/evaluations/${id}`) });
  const active = !!run.data && ACTIVE.includes(run.data.status);
  const progress = useQuery({
    queryKey: useProjectKey("evaluation", id, "progress"),
    queryFn: () => get<EvalProgress>(`/evaluations/${id}/progress`),
    enabled: active,
    refetchInterval: active ? 1500 : false,
  });
  useCrumb(run.data?.name ?? null);

  // When polling sees the run finish, reload the full detail (summary, regression) once.
  const lastStatus = React.useRef<string | null>(null);
  React.useEffect(() => {
    const s = progress.data?.status;
    if (s && lastStatus.current && s !== lastStatus.current && !ACTIVE.includes(s)) {
      qc.invalidateQueries({ queryKey: ["evaluation"] });
      qc.invalidateQueries({ queryKey: ["evaluations"] });
      if (s === "completed") toast.success("Evaluation completed");
    }
    lastStatus.current = s ?? lastStatus.current;
  }, [progress.data?.status, qc]);

  const action = useMutation({
    mutationFn: (a: "cancel" | "retry-failed") => post(`/evaluations/${id}/${a}`),
    onSuccess: (_, a) => {
      toast.success(a === "cancel" ? "Cancellation requested" : "Retrying failed items");
      qc.invalidateQueries({ queryKey: ["evaluation"] });
      qc.invalidateQueries({ queryKey: ["evaluations"] });
    },
    onError: (e) => toastError(e),
  });

  const tab = params.get("tab") ?? "results";
  const setTab = (t: string) => router.replace(`${pathname}?tab=${t}`, { scroll: false });

  if (run.isLoading) return <Skeleton className="h-[70vh]" />;
  if (run.isError || !run.data)
    return (
      <Panel>
        <ErrorState error={run.error} onRetry={() => run.refetch()} />
      </Panel>
    );
  const r = run.data;
  const variants = (r.variants ?? []) as unknown as VariantInfo[];
  const metrics = (r.metrics ?? []) as unknown as RunMetricInfo[];
  const summaries = ((r.summary as { variants?: Record<string, VariantSummary> }).variants ?? {}) as Record<string, VariantSummary>;
  const regression = r.regression as RegressionReport | null;
  const color = (k: string) => SERIES[Math.max(0, variants.findIndex((v) => v.key === k)) % SERIES.length];
  const p = progress.data;
  const cfg = r.configuration as { dataset?: { dataset_id?: string; name?: string; version_number?: number } };

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link href="/evaluations" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
            <ArrowLeft className="size-3" /> Evaluations
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{r.name}</h1>
            <StatusBadge status={p?.status ?? r.status} />
            {r.is_simulated && <SimulatedBadge />}
            {r.regressed === true && <Badge tone="crit">regressed vs baseline</Badge>}
            {r.regressed === false && <Badge tone="good">no regression</Badge>}
          </div>
          <p className="mt-1 text-xs text-subtle">
            {cfg.dataset?.dataset_id ? (
              <Link href={`/datasets/${cfg.dataset.dataset_id}?v=${cfg.dataset.version_number}`} className="hover:text-fg hover:underline">
                {cfg.dataset.name} v{cfg.dataset.version_number}
              </Link>
            ) : (
              "dataset deleted"
            )}
            {r.experiment_id && (
              <>
                {" · "}
                <Link href={`/experiments/${r.experiment_id}`} className="hover:text-fg hover:underline">
                  experiment
                </Link>
              </>
            )}
            {" · "}
            {variants.length} variant{variants.length === 1 ? "" : "s"} · {metrics.length} metrics · started {r.started_at ? dateTime(r.started_at) : "—"}
            {r.created_by_email ? ` by ${r.created_by_email}` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {can("evals:run") && active && (
            <Button variant="secondary" loading={action.isPending && action.variables === "cancel"} onClick={() => action.mutate("cancel")}>
              <Square /> Cancel
            </Button>
          )}
          {can("evals:run") && !active && r.failed_items > 0 && (
            <Button variant="secondary" loading={action.isPending && action.variables === "retry-failed"} onClick={() => action.mutate("retry-failed")}>
              <RotateCcw /> Retry {r.failed_items} failed
            </Button>
          )}
          {!active && (
            <Menu>
              <MenuTrigger asChild>
                <Button variant="secondary">
                  <Download /> Export
                </Button>
              </MenuTrigger>
              <MenuContent>
                {(["csv", "json"] as const).map((f) => (
                  <MenuItem key={f} onSelect={() => downloadFile(`/evaluations/${id}/export`, { format: f }, `evaluation-${id}.${f}`).catch((e) => toastError(e))}>
                    Results as {f.toUpperCase()}
                  </MenuItem>
                ))}
              </MenuContent>
            </Menu>
          )}
          {can("evals:run") && !active && (
            <Confirm
              trigger={
                <Button variant="danger-ghost" size="icon" aria-label="Delete run">
                  <Trash2 />
                </Button>
              }
              title="Delete this evaluation run?"
              description="Its results are removed. Runs used as a baseline by other runs keep the regression reports already computed."
              confirmLabel="Delete run"
              onConfirm={async () => {
                try {
                  await del(`/evaluations/${id}`);
                  toast.success("Run deleted");
                  qc.invalidateQueries({ queryKey: ["evaluations"] });
                  router.push("/evaluations");
                } catch (e) {
                  toastError(e);
                }
              }}
            />
          )}
        </div>
      </div>

      {r.is_simulated && (
        <p className="mb-4 rounded-md border border-line bg-panel px-3 py-2 text-xs text-muted">
          Simulated run: outputs come from the offline mock provider. Scores are deterministic and useful for testing the pipeline, not for judging real model quality.
        </p>
      )}
      {r.error && (
        <p className="mb-4 flex items-start gap-2 rounded-md border border-crit/40 bg-crit-soft px-3 py-2 text-sm text-crit">
          <TriangleAlert className="mt-0.5 size-4 shrink-0" /> {r.error}
        </p>
      )}

      {active && (
        <Panel className="mb-4 p-4" aria-live="polite">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2 text-sm">
            <span>
              <span className="font-semibold tabular-nums">{num((p?.completed ?? r.completed_items) + (p?.failed ?? r.failed_items))}</span> of {num(p?.total ?? r.total_items)} executions
              {(p?.failed ?? 0) > 0 && <span className="text-crit"> · {p!.failed} failed</span>}
            </span>
            <span className="text-xs text-subtle tabular-nums">
              {p?.elapsed_seconds != null && `${ms(p.elapsed_seconds * 1000)} elapsed`}
              {p?.eta_seconds != null && ` · about ${ms(p.eta_seconds * 1000)} left`}
            </span>
          </div>
          <Progress value={p?.percent ?? 0} />
        </Panel>
      )}

      {Object.keys(summaries).length > 0 && <Scorecard variants={variants} metrics={metrics} summaries={summaries} color={color} />}
      {regression && <Regression report={regression} variants={variants} />}

      <Tabs value={tab} onValueChange={setTab} className="mt-4">
        <TabsList>
          <TabsTrigger value="results">Results</TabsTrigger>
          {variants.length > 1 && <TabsTrigger value="side-by-side">Side by side</TabsTrigger>}
          <TabsTrigger value="distributions">Distributions</TabsTrigger>
          <TabsTrigger value="configuration">Configuration</TabsTrigger>
        </TabsList>
        <TabsContent value="results">{tab === "results" && <Results runId={id} variants={variants} metrics={metrics} color={color} live={active} />}</TabsContent>
        <TabsContent value="side-by-side">{tab === "side-by-side" && <SideBySide runId={id} metrics={metrics} color={color} />}</TabsContent>
        <TabsContent value="distributions">{tab === "distributions" && <Distributions variants={variants} metrics={metrics} summaries={summaries} color={color} />}</TabsContent>
        <TabsContent value="configuration">
          {tab === "configuration" && (
            <Panel className="p-4">
              <JsonView value={r.configuration} />
            </Panel>
          )}
        </TabsContent>
      </Tabs>
    </>
  );
}

function Swatch({ color }: { color: string }) {
  return <span className="inline-block size-2 shrink-0 rounded-sm" style={{ background: color }} aria-hidden />;
}

// Metrics where a lower score is better are scored so that higher is still better (e.g. unsupported_claims = share of supported).
function Scorecard({ variants, metrics, summaries, color }: { variants: VariantInfo[]; metrics: RunMetricInfo[]; summaries: Record<string, VariantSummary>; color: (k: string) => string }) {
  const cols = variants.filter((v) => summaries[v.key]);
  const best = (vals: (number | null | undefined)[], lower = false) => {
    const nums = vals.filter((v): v is number => v != null);
    if (nums.length < 2) return null;
    return lower ? Math.min(...nums) : Math.max(...nums);
  };
  const opRows: { label: string; get: (s: VariantSummary) => number | null | undefined; fmt: (v: number | null | undefined) => string; lower?: boolean }[] = [
    { label: "Failure rate", get: (s) => s.failure_rate, fmt: (v) => pct(v), lower: true },
    { label: "Latency p50", get: (s) => s.latency_ms.p50, fmt: ms, lower: true },
    { label: "Latency p95", get: (s) => s.latency_ms.p95, fmt: ms, lower: true },
    { label: "First token p50", get: (s) => s.ttft_ms?.p50, fmt: ms, lower: true },
    { label: "Output tokens / s", get: (s) => s.tokens.throughput_tokens_per_s, fmt: (v) => num(v, 1) },
    { label: "Est. cost (total)", get: (s) => s.cost.total, fmt: usd, lower: true },
    { label: "Est. cost per record", get: (s) => s.cost.per_item, fmt: usd, lower: true },
  ];
  const weighted = cols.some((v) => summaries[v.key].weighted_score != null);

  return (
    <Panel>
      <PanelHeader title="Scorecard" description={cols.length > 1 ? "Mean score per variant. The best value in each row is marked." : "Mean score and pass rate per metric"} />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line text-left text-xs text-subtle">
              <th className="px-4 py-2 font-medium">Metric</th>
              {cols.map((v) => (
                <th key={v.key} className="px-4 py-2 text-right font-medium">
                  <span className="inline-flex items-center gap-1.5 text-fg">
                    <Swatch color={color(v.key)} />
                    {v.label}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {weighted && (
              <tr className="border-b border-line">
                <td className="px-4 py-2 font-medium">Weighted score</td>
                {cols.map((v) => (
                  <td key={v.key} className="px-4 py-2 text-right font-mono tabular-nums">
                    {score(summaries[v.key].weighted_score)}
                  </td>
                ))}
              </tr>
            )}
            {metrics.map((m) => {
              const vals = cols.map((v) => summaries[v.key].metrics[m.name]?.mean);
              const top = best(vals);
              return (
                <tr key={m.name} className="border-b border-line">
                  <td className="px-4 py-2">
                    <span className="font-medium">{metricLabel(m.name)}</span>
                    {m.threshold != null && <span className="ml-2 text-xs text-subtle">pass ≥ {m.threshold}</span>}
                  </td>
                  {cols.map((v) => {
                    const s = summaries[v.key].metrics[m.name] as MetricSummary | undefined;
                    const isBest = top != null && s?.mean === top;
                    return (
                      <td key={v.key} className="px-4 py-2 text-right">
                        <span className={cn("font-mono tabular-nums", isBest && "font-semibold text-fg")}>
                          {isBest && <span className="mr-1 text-2xs font-sans text-accent">best</span>}
                          {score(s?.mean)}
                        </span>
                        <span className="block text-2xs text-subtle tabular-nums">
                          {s?.pass_rate != null ? `${pct(s.pass_rate, 0)} pass` : "—"}
                          {s?.skipped ? ` · ${s.skipped} skipped` : ""}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              );
            })}
            {opRows.map((row) => {
              const vals = cols.map((v) => row.get(summaries[v.key]));
              const top = best(vals, row.lower);
              return (
                <tr key={row.label} className="border-b border-line last:border-0 text-muted">
                  <td className="px-4 py-2">{row.label}</td>
                  {cols.map((v, i) => (
                    <td key={v.key} className={cn("px-4 py-2 text-right font-mono tabular-nums", top != null && vals[i] === top && "text-fg")}>
                      {row.fmt(vals[i])}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function Regression({ report, variants }: { report: RegressionReport; variants: VariantInfo[] }) {
  const label = (k: string) => variants.find((v) => v.key === k)?.label ?? k;
  const regressed = report.comparisons.filter((c) => c.regressed);
  const [showAll, setShowAll] = React.useState(false);
  const rows = showAll ? report.comparisons : regressed.length ? regressed : report.comparisons.slice(0, 8);
  return (
    <Panel className="mt-4">
      <PanelHeader
        title={report.regressed ? `Regressed on ${report.regressed_metrics.map(metricLabel).join(", ")}` : "No regression against the baseline"}
        description={
          <>
            Compared with{" "}
            <Link href={`/evaluations/${report.baseline_run_id}`} className="text-accent hover:underline">
              {report.baseline_name}
            </Link>
            . A metric regresses when its mean drops by more than {report.thresholds.absolute} and more than {report.thresholds.percentage}%.
          </>
        }
      />
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-line text-left text-xs text-subtle">
              <th className="px-4 py-2 font-medium">Variant</th>
              <th className="px-4 py-2 font-medium">Metric</th>
              <th className="px-4 py-2 text-right font-medium">Baseline</th>
              <th className="px-4 py-2 text-right font-medium">This run</th>
              <th className="px-4 py-2 text-right font-medium">Change</th>
              <th className="px-4 py-2 font-medium">Result</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c, i) => (
              <tr key={i} className="border-b border-line last:border-0">
                <td className="max-w-64 truncate px-4 py-2 text-xs">{label(c.variant_key)}</td>
                <td className="px-4 py-2">{metricLabel(c.metric)}</td>
                <td className="px-4 py-2 text-right font-mono tabular-nums">{score(c.baseline)}</td>
                <td className="px-4 py-2 text-right font-mono tabular-nums">{score(c.current)}</td>
                <td className={cn("px-4 py-2 text-right font-mono tabular-nums", c.regressed ? "text-crit" : (c.delta ?? 0) > 0 ? "text-good" : "text-muted")}>
                  {signed(c.delta, 3)} <span className="text-2xs">({signed(c.pct_change, 1)}%)</span>
                </td>
                <td className="px-4 py-2">{c.regressed ? <Badge tone="crit">regressed</Badge> : <span className="text-xs text-subtle">within threshold</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {report.comparisons.length > rows.length || showAll ? (
        <button type="button" className="w-full cursor-pointer border-t border-line py-2 text-xs text-accent hover:underline" onClick={() => setShowAll(!showAll)}>
          {showAll ? "Show fewer" : `Show all ${report.comparisons.length} comparisons`}
        </button>
      ) : null}
      {Object.entries(report.record_regressions ?? {}).some(([, recs]) => recs.length) && (
        <div className="border-t border-line px-4 py-3">
          <p className="mb-2 text-xs font-medium text-muted">Records that got worse</p>
          <ul className="space-y-1 text-xs">
            {Object.entries(report.record_regressions)
              .flatMap(([metric, recs]) => recs.map((rec) => ({ metric, rec })))
              .slice(0, 8)
              .map(({ metric, rec }) => (
                <li key={`${metric}:${rec.record_key}:${rec.model}`}>
                  <Mono>{rec.record_key}</Mono> · {metricLabel(metric)} {score(rec.baseline)} → <span className="text-crit">{score(rec.current)}</span> <span className="text-subtle">({rec.model})</span>
                </li>
              ))}
          </ul>
        </div>
      )}
    </Panel>
  );
}

function Results({ runId, variants, metrics, color, live }: { runId: string; variants: VariantInfo[]; metrics: RunMetricInfo[]; color: (k: string) => string; live: boolean }) {
  const [variant, setVariant] = React.useState("");
  const [status, setStatus] = React.useState("");
  const [failing, setFailing] = React.useState("");
  const [sort, setSort] = React.useState("index");
  const [q, setQ] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [page, setPage] = React.useState(1);
  const [open, setOpen] = React.useState<string | null>(null);
  React.useEffect(() => {
    const t = setTimeout(() => {
      setDebounced(q.trim());
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const [sortKey, direction] = sort.split(":") as [string, string | undefined];
  const query = {
    variant_key: variant || undefined,
    status: status || undefined,
    failing_metric: failing || undefined,
    sort: sortKey.startsWith("metric=") ? "score" : sortKey,
    sort_metric: sortKey.startsWith("metric=") ? sortKey.slice(7) : undefined,
    direction: direction ?? "asc",
    q: debounced || undefined,
    page,
    page_size: 25,
    include_messages: true,
  };
  const results = useQuery({
    queryKey: useProjectKey("evaluation", runId, "results", query),
    queryFn: () => get<Page<EvalResult>>(`/evaluations/${runId}/results`, query),
    placeholderData: keepPreviousData,
    refetchInterval: live ? 3000 : false,
  });
  const pages = results.data ? Math.max(1, Math.ceil(results.data.total / results.data.page_size)) : 1;
  const reset = <T,>(fn: (v: T) => void) => (v: T) => {
    fn(v);
    setPage(1);
  };

  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search outputs" className="w-48" aria-label="Search outputs" />
        {variants.length > 1 && (
          <NativeSelect aria-label="Variant" value={variant} onChange={(e) => reset(setVariant)(e.target.value)} className="w-56">
            <option value="">All variants</option>
            {variants.map((v) => (
              <option key={v.key} value={v.key}>
                {v.label}
              </option>
            ))}
          </NativeSelect>
        )}
        <NativeSelect aria-label="Failing metric" value={failing} onChange={(e) => reset(setFailing)(e.target.value)} className="w-48">
          <option value="">Any result</option>
          {metrics.map((m) => (
            <option key={m.name} value={m.name}>
              Failing {metricLabel(m.name)}
            </option>
          ))}
        </NativeSelect>
        <NativeSelect aria-label="Execution status" value={status} onChange={(e) => reset(setStatus)(e.target.value)} className="w-36">
          <option value="">Any status</option>
          <option value="completed">Completed</option>
          <option value="failed">Execution failed</option>
        </NativeSelect>
        <NativeSelect aria-label="Sort" value={sort} onChange={(e) => reset(setSort)(e.target.value)} className="w-48">
          <option value="index">Record order</option>
          <option value="score:asc">Lowest average score</option>
          <option value="score:desc">Highest average score</option>
          {metrics.map((m) => (
            <option key={m.name} value={`metric=${m.name}:asc`}>
              Lowest {metricLabel(m.name)}
            </option>
          ))}
          <option value="latency:desc">Slowest</option>
          <option value="cost:desc">Most expensive</option>
        </NativeSelect>
        {results.data && <span className="ml-auto text-xs text-subtle">{num(results.data.total)} results</span>}
      </div>
      {results.isLoading ? (
        <LoadingRows rows={8} />
      ) : results.isError ? (
        <ErrorState error={results.error} onRetry={() => results.refetch()} />
      ) : !results.data?.items.length ? (
        <EmptyState title={live ? "Results appear as records finish" : "No results match"} description={live ? undefined : "Clear a filter to see more."} />
      ) : (
        <ul className={cn(results.isFetching && !live && "opacity-70")}>
          {results.data.items.map((res) => {
            const isOpen = open === res.id;
            const mr = res.metric_results as Record<string, { score: number | null; passed: boolean | null; explanation: string; details?: unknown; skipped?: boolean }>;
            return (
              <li key={res.id} className="border-b border-line last:border-0">
                <button type="button" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : res.id)} className="flex w-full cursor-pointer items-start gap-3 px-4 py-2.5 text-left hover:bg-panel-2">
                  <ChevronRight className={cn("mt-1 size-3.5 shrink-0 text-subtle transition-transform", isOpen && "rotate-90")} />
                  <span className="w-10 shrink-0 font-mono text-xs text-subtle">#{res.record_index + 1}</span>
                  <span className="min-w-0 flex-1">
                    {variants.length > 1 && (
                      <span className="mb-0.5 flex items-center gap-1.5 text-2xs text-subtle">
                        <Swatch color={color(res.variant_key)} />
                        {res.variant_label}
                      </span>
                    )}
                    <span className="line-clamp-2 text-sm">{res.status === "failed" ? <span className="text-crit">Execution failed: {String((res.error_details as { message?: string } | null)?.message ?? "error")}</span> : res.actual_output}</span>
                  </span>
                  <span className="flex max-w-[45%] shrink-0 flex-wrap justify-end gap-1">
                    {metrics.map((m) => {
                      const x = mr[m.name];
                      if (!x) return null;
                      return (
                        <Badge key={m.name} tone={x.skipped ? "neutral" : x.passed ? "good" : "crit"} title={`${metricLabel(m.name)}: ${x.explanation}`}>
                          {metricLabel(m.name)} {x.skipped ? "skipped" : score(x.score)}
                        </Badge>
                      );
                    })}
                  </span>
                </button>
                {isOpen && <ResultDetail res={res} metrics={metrics} />}
              </li>
            );
          })}
        </ul>
      )}
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 border-t border-line px-4 py-2 text-xs text-subtle">
          Page {page} of {pages}
          <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}
    </Panel>
  );
}

function ResultDetail({ res, metrics }: { res: EvalResult; metrics: RunMetricInfo[] }) {
  const mr = res.metric_results as Record<string, { score: number | null; passed: boolean | null; explanation: string; details?: unknown; skipped?: boolean }>;
  return (
    <div className="grid gap-4 border-t border-line bg-sunken/40 px-4 py-4 lg:grid-cols-2">
      <div className="min-w-0 space-y-3">
        <Block title="Input">
          <JsonView value={res.input} />
        </Block>
        {res.expected_output && (
          <Block title="Expected output">
            <p className="text-sm whitespace-pre-wrap">{res.expected_output}</p>
          </Block>
        )}
        <Block title="Actual output">
          <p className="rounded-md border border-line bg-panel p-3 text-sm whitespace-pre-wrap">{res.actual_output ?? "—"}</p>
        </Block>
        {res.reference_context.length > 0 && (
          <Block title="Reference context">
            <ol className="space-y-1">
              {res.reference_context.map((c, i) => (
                <li key={i} className="rounded border border-line bg-panel px-2 py-1 text-xs">
                  {c}
                </li>
              ))}
            </ol>
          </Block>
        )}
        {res.rendered_messages && (
          <details>
            <summary className="cursor-pointer text-xs text-subtle">Prompt sent to the model</summary>
            <div className="mt-2">
              <MessagesView value={res.rendered_messages} />
            </div>
          </details>
        )}
      </div>
      <div className="min-w-0 space-y-3">
        <Block title="Scores">
          <ul className="divide-y divide-line rounded-md border border-line bg-panel">
            {metrics.map((m) => {
              const x = mr[m.name];
              if (!x) return null;
              return (
                <li key={m.name} className="px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium">{metricLabel(m.name)}</span>
                    <span className="ml-auto font-mono text-sm tabular-nums">{x.skipped ? "—" : score(x.score)}</span>
                    {x.skipped ? <Badge>skipped</Badge> : x.passed ? <Badge tone="good">pass</Badge> : <Badge tone="crit">fail</Badge>}
                  </div>
                  <p className="mt-0.5 text-xs text-muted">{x.explanation}</p>
                  {x.details != null && Object.keys(x.details as object).length > 0 && (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-2xs text-subtle">Details</summary>
                      <JsonView value={x.details} />
                    </details>
                  )}
                </li>
              );
            })}
          </ul>
        </Block>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-subtle">
          <span>
            Latency <Mono className="text-fg">{ms(res.execution_latency_ms)}</Mono>
          </span>
          <span>
            First token <Mono className="text-fg">{ms(res.time_to_first_token_ms)}</Mono>
          </span>
          <span>
            Tokens <Mono className="text-fg">{compact(res.input_tokens)} → {compact(res.output_tokens)}</Mono>
          </span>
          <span>
            Est. cost <Mono className="text-fg">{usd(res.estimated_cost)}</Mono>
          </span>
          <span>
            Record <Mono className="text-fg">{res.record_key}</Mono>
          </span>
        </div>
        {res.error_details && (
          <Block title="Error">
            <JsonView value={res.error_details} />
          </Block>
        )}
      </div>
    </div>
  );
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h3 className="mb-1 text-2xs font-medium text-subtle">{title}</h3>
      {children}
    </section>
  );
}

function SideBySide({ runId, metrics, color }: { runId: string; metrics: RunMetricInfo[]; color: (k: string) => string }) {
  const [metric, setMetric] = React.useState(metrics[0]?.name ?? "");
  const [onlyDiff, setOnlyDiff] = React.useState(false);
  const [page, setPage] = React.useState(1);
  const query = { metric, only_disagreements: onlyDiff, page, page_size: 10 };
  const cmp = useQuery({
    queryKey: useProjectKey("evaluation", runId, "record-comparison", query),
    queryFn: () => get<RecordComparison>(`/evaluations/${runId}/record-comparison`, query),
    placeholderData: keepPreviousData,
  });
  const pages = cmp.data ? Math.max(1, Math.ceil(cmp.data.total / cmp.data.page_size)) : 1;
  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
        <NativeSelect
          aria-label="Metric"
          value={metric}
          onChange={(e) => {
            setMetric(e.target.value);
            setPage(1);
          }}
          className="w-56"
        >
          {metrics.map((m) => (
            <option key={m.name} value={m.name}>
              Score by {metricLabel(m.name)}
            </option>
          ))}
        </NativeSelect>
        <label className="flex items-center gap-2 text-sm">
          <Checkbox
            checked={onlyDiff}
            onCheckedChange={(c) => {
              setOnlyDiff(!!c);
              setPage(1);
            }}
          />
          Only records where variants disagree (pass vs fail)
        </label>
        {cmp.data && <span className="ml-auto text-xs text-subtle">{num(cmp.data.total)} records</span>}
      </div>
      {cmp.isLoading ? (
        <LoadingRows rows={6} />
      ) : cmp.isError ? (
        <ErrorState error={cmp.error} onRetry={() => cmp.refetch()} />
      ) : !cmp.data?.items.length ? (
        <EmptyState title={onlyDiff ? "All variants agree on every record" : "No results yet"} />
      ) : (
        <ul>
          {cmp.data.items.map((rec) => (
            <li key={rec.record_id} className="border-b border-line px-4 py-3 last:border-0">
              <p className="mb-2 text-sm">
                <span className="mr-2 font-mono text-xs text-subtle">#{rec.index + 1}</span>
                {inputPreview(rec.input)}
              </p>
              {rec.expected_output && <p className="mb-2 text-xs text-subtle">Expected: {rec.expected_output}</p>}
              <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${Math.min(cmp.data!.variants.length, 3)}, minmax(0, 1fr))` }}>
                {cmp.data!.variants.map((v) => {
                  const o = rec.outputs[v.key];
                  return (
                    <div key={v.key} className="min-w-0 rounded-md border border-line bg-panel-2/50 p-2.5">
                      <div className="mb-1 flex items-center gap-1.5 text-2xs text-subtle">
                        <Swatch color={color(v.key)} />
                        <span className="truncate">{v.label}</span>
                        {o && (o.passed == null ? <Badge className="ml-auto">—</Badge> : <Badge className="ml-auto" tone={o.passed ? "good" : "crit"}>{score(o.score)}</Badge>)}
                      </div>
                      <p className="text-sm whitespace-pre-wrap">{o ? (o.status === "failed" ? <span className="text-crit">Execution failed</span> : o.output) : <span className="text-subtle">No result</span>}</p>
                      {o?.explanation && <p className="mt-1 text-2xs text-subtle">{o.explanation}</p>}
                    </div>
                  );
                })}
              </div>
            </li>
          ))}
        </ul>
      )}
      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 border-t border-line px-4 py-2 text-xs text-subtle">
          Page {page} of {pages}
          <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>
            Previous
          </Button>
          <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>
            Next
          </Button>
        </div>
      )}
    </Panel>
  );
}

function Distributions({ variants, metrics, summaries, color }: { variants: VariantInfo[]; metrics: RunMetricInfo[]; summaries: Record<string, VariantSummary>; color: (k: string) => string }) {
  const [metric, setMetric] = React.useState(metrics[0]?.name ?? "");
  const bins = (h: number[]) => h.map((count, i) => ({ bucket: `${(i / 10).toFixed(1)}–${((i + 1) / 10).toFixed(1)}`, count }));
  const cols = variants.filter((v) => summaries[v.key]?.metrics[metric]);
  if (!Object.keys(summaries).length) return <Panel><EmptyState title="Distributions appear when the run completes" /></Panel>;
  return (
    <Panel>
      <div className="flex items-center gap-3 border-b border-line px-4 py-3">
        <NativeSelect aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value)} className="w-56">
          {metrics.map((m) => (
            <option key={m.name} value={m.name}>
              {metricLabel(m.name)}
            </option>
          ))}
        </NativeSelect>
        <span className="text-xs text-subtle">Records per score bucket, one chart per variant</span>
      </div>
      <div className={cn("grid gap-4 p-4", cols.length > 1 && "md:grid-cols-2", cols.length > 2 && "xl:grid-cols-3")}>
        {cols.map((v) => {
          const s = summaries[v.key].metrics[metric];
          return (
            <figure key={v.key} className="min-w-0">
              <figcaption className="mb-1 flex items-center gap-1.5 text-xs">
                <Swatch color={color(v.key)} />
                <span className="truncate font-medium">{v.label}</span>
                <span className="ml-auto text-subtle tabular-nums">
                  mean {score(s.mean)} · median {score(s.median)} · n {s.n}
                </span>
              </figcaption>
              <Histogram data={bins(s.histogram)} color={color(v.key)} unit="records" height={150} />
            </figure>
          );
        })}
      </div>
    </Panel>
  );
}
