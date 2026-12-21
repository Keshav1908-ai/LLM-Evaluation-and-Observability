"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, Pin, Play, Trash2 } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { ChartFrame, TimeLines, type SeriesDef } from "@/components/charts";
import { EmptyState, ErrorState, Mono, SimulatedBadge, StatusBadge, toastError } from "@/components/common";
import { useCrumb } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Field, NativeSelect } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge, Panel, PanelHeader, Skeleton, Switch } from "@/components/ui/primitives";
import { del, get, patch, post } from "@/lib/api/client";
import type { CompareRow, DatasetDetail, Evaluation, ExperimentDetail, Prompt } from "@/lib/api/types";
import { ago, dateTime, metricLabel, ms, pct, score, usd } from "@/lib/format";
import { cn, SERIES } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

type Compare = { experiment_id: string; metrics: string[]; rows: CompareRow[]; history: (Record<string, number | string | null> & { run_id: string; run_name: string; created_at: string })[]; baseline_run_id: string | null };

export default function ExperimentPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const { can } = useWorkspace();
  const exp = useQuery({
    queryKey: useProjectKey("experiment", id),
    queryFn: () => get<ExperimentDetail>(`/experiments/${id}`),
    refetchInterval: (q) => (q.state.data?.runs.some((r) => r.status === "running" || r.status === "queued") ? 2000 : false),
  });
  const running = !!exp.data?.runs.some((r) => r.status === "running" || r.status === "queued");
  const compare = useQuery({ queryKey: useProjectKey("experiment", id, "compare", exp.data?.runs.filter((r) => r.status === "completed").length), queryFn: () => get<Compare>(`/experiments/${id}/compare`), enabled: !!exp.data });
  useCrumb(exp.data?.name ?? null);
  const [rerunOpen, setRerunOpen] = React.useState(false);
  const [metric, setMetric] = React.useState<string | null>(null);

  const setBaseline = useMutation({
    mutationFn: (runId: string | null) => patch(`/experiments/${id}`, { baseline_run_id: runId }),
    onSuccess: (_, runId) => {
      toast.success(runId ? "Baseline pinned" : "Baseline unpinned: each run compares with the previous one");
      qc.invalidateQueries({ queryKey: ["experiment"] });
    },
    onError: (e) => toastError(e),
  });

  if (exp.isLoading) return <Skeleton className="h-[70vh]" />;
  if (exp.isError || !exp.data)
    return (
      <Panel>
        <ErrorState error={exp.error} onRetry={() => exp.refetch()} />
      </Panel>
    );
  const x = exp.data;
  const cmp = compare.data;
  const metrics = cmp?.metrics ?? [];
  const activeMetric = metric && metrics.includes(metric) ? metric : metrics[0];
  // Stable colour per variant label, in order of first appearance across runs.
  const labels = [...new Set((cmp?.rows ?? []).map((r) => r.label))].slice(0, SERIES.length);
  const series: SeriesDef[] = labels.map((l, i) => ({ key: `${l}::${activeMetric}`, label: l, color: SERIES[i] }));
  const history = (cmp?.history ?? []).map((h) => ({ ...h, bucket: h.created_at }));
  const cfg = x.configuration as { dataset_id?: string; metrics?: { name: string }[] };

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link href="/experiments" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
            <ArrowLeft className="size-3" /> Experiments
          </Link>
          <h1 className="text-xl font-semibold tracking-tight">{x.name}</h1>
          {x.description && <p className="mt-1 max-w-2xl text-sm text-muted">{x.description}</p>}
          <p className="mt-1 text-xs text-subtle">
            {x.run_count} run{x.run_count === 1 ? "" : "s"} · {(cfg.metrics ?? []).length} metrics · baseline: {x.baseline_run_id ? "pinned run" : "previous completed run"}
          </p>
        </div>
        <div className="flex gap-2">
          {can("evals:run") && (
            <Button variant="primary" onClick={() => setRerunOpen(true)} disabled={running}>
              <Play /> {running ? "Run in progress" : "Run again"}
            </Button>
          )}
          {can("experiments:write") && (
            <Confirm
              trigger={
                <Button variant="danger-ghost" size="icon" aria-label="Delete experiment">
                  <Trash2 />
                </Button>
              }
              title={`Delete “${x.name}”?`}
              description="The experiment is removed. Its evaluation runs are kept and stay visible under Evaluations."
              confirmLabel="Delete experiment"
              onConfirm={async () => {
                try {
                  await del(`/experiments/${id}`);
                  toast.success("Experiment deleted");
                  qc.invalidateQueries({ queryKey: ["experiments"] });
                  router.push("/experiments");
                } catch (e) {
                  toastError(e);
                }
              }}
            />
          )}
        </div>
      </div>

      {metrics.length > 0 && history.length > 0 && (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-1.5" role="group" aria-label="Metric">
            <span className="mr-1 text-xs text-subtle">Metric</span>
            {metrics.map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={m === activeMetric}
                onClick={() => setMetric(m)}
                className="h-6 cursor-pointer rounded border border-line px-2 text-xs text-muted hover:text-fg aria-pressed:border-accent aria-pressed:bg-accent-soft aria-pressed:text-accent"
              >
                {metricLabel(m)}
              </button>
            ))}
          </div>
          <ChartFrame
            title={`${metricLabel(activeMetric)} across runs`}
            description="Mean score per variant for each completed run, oldest first"
            data={history}
            xKey="bucket"
            xFormat={(v) => dateTime(v)}
            format={score}
            series={series}
          >
            <TimeLines dots data={history} xKey="bucket" xFormat={(v) => dateTime(v)} format={score} series={series} yDomain={[0, 1]} />
          </ChartFrame>
        </>
      )}

      <Panel className="mt-4">
        <PanelHeader title="Runs" description="Newest first. Pin a run as the baseline to compare every later run against it." />
        {!x.runs.length ? (
          <EmptyState title="No runs yet" description="Run the experiment to get its first results." />
        ) : (
          <ul>
            {x.runs.map((r) => (
              <RunRow key={r.id} run={r} isBaseline={x.baseline_run_id === r.id} canPin={can("experiments:write") && r.status === "completed"} onPin={(pin) => setBaseline.mutate(pin ? r.id : null)} />
            ))}
          </ul>
        )}
      </Panel>

      {cmp && cmp.rows.length > 0 && (
        <Panel className="mt-4">
          <PanelHeader title="Comparison" description="Every variant of every completed run. Best value per column is marked." />
          <ComparisonTable rows={cmp.rows} metrics={metrics} baselineId={cmp.baseline_run_id} colorOf={(l) => SERIES[labels.indexOf(l)] ?? "var(--line-strong)"} />
        </Panel>
      )}

      {rerunOpen && <RerunDialog experiment={x} datasetId={cfg.dataset_id} onClose={() => setRerunOpen(false)} />}
    </>
  );
}

function RunRow({ run, isBaseline, canPin, onPin }: { run: Evaluation; isBaseline: boolean; canPin: boolean; onPin: (pin: boolean) => void }) {
  const done = run.completed_items + run.failed_items;
  return (
    <li className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5 last:border-0">
      <StatusBadge status={run.status} />
      <Link href={`/evaluations/${run.id}`} className="min-w-0 flex-1 hover:underline">
        <span className="font-medium">{run.name}</span>
        <span className="ml-2 text-xs text-subtle">
          {run.dataset_name} v{run.dataset_version} · {ago(run.created_at)}
          {(run.status === "running" || run.status === "queued") && ` · ${done}/${run.total_items}`}
        </span>
      </Link>
      {run.is_simulated && <SimulatedBadge />}
      {run.regressed === true && <Badge tone="crit">regressed</Badge>}
      {run.regressed === false && <Badge tone="good">no regression</Badge>}
      {isBaseline && (
        <Badge tone="accent">
          <Pin /> baseline
        </Badge>
      )}
      {canPin && (
        <Button size="sm" variant="ghost" onClick={() => onPin(!isBaseline)}>
          {isBaseline ? "Unpin" : "Pin as baseline"}
        </Button>
      )}
    </li>
  );
}

function ComparisonTable({ rows, metrics, baselineId, colorOf }: { rows: CompareRow[]; metrics: string[]; baselineId: string | null; colorOf: (label: string) => string }) {
  const sorted = [...rows].sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const best = (vals: (number | null)[], lower = false) => {
    const n = vals.filter((v): v is number => v != null);
    return n.length > 1 ? (lower ? Math.min(...n) : Math.max(...n)) : null;
  };
  const metricBest = Object.fromEntries(metrics.map((m) => [m, best(rows.map((r) => r.metrics[m] ?? null))]));
  const latBest = best(rows.map((r) => r.latency_p50), true);
  const costBest = best(rows.map((r) => r.cost_total), true);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-line text-left text-xs text-subtle">
            <th className="px-4 py-2 font-medium">Run · variant</th>
            {metrics.map((m) => (
              <th key={m} className="px-3 py-2 text-right font-medium whitespace-nowrap">
                {metricLabel(m)}
              </th>
            ))}
            <th className="px-3 py-2 text-right font-medium">p50</th>
            <th className="px-3 py-2 text-right font-medium">Failures</th>
            <th className="px-4 py-2 text-right font-medium">Est. cost</th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((r) => (
            <tr key={`${r.run_id}:${r.variant_key}`} className="border-b border-line last:border-0">
              <td className="px-4 py-2">
                <Link href={`/evaluations/${r.run_id}`} className="block max-w-80 hover:underline">
                  <span className="flex items-center gap-1.5 truncate font-medium">
                    <span className="size-2 shrink-0 rounded-sm" style={{ background: colorOf(r.label) }} aria-hidden />
                    {r.label}
                  </span>
                  <span className="block truncate text-xs text-subtle">
                    {r.run_name}
                    {r.run_id === baselineId && " · baseline"}
                    {r.regressed && <span className="text-crit"> · regressed</span>}
                  </span>
                </Link>
              </td>
              {metrics.map((m) => {
                const v = r.metrics[m];
                const top = metricBest[m] != null && v === metricBest[m];
                return (
                  <td key={m} className={cn("px-3 py-2 text-right font-mono tabular-nums", top ? "font-semibold text-fg" : "text-muted")}>
                    {top && <span className="mr-1 font-sans text-2xs text-accent">best</span>}
                    {score(v)}
                    <span className="block font-sans text-2xs text-subtle">{r.pass_rates[m] != null ? `${pct(r.pass_rates[m], 0)} pass` : ""}</span>
                  </td>
                );
              })}
              <td className={cn("px-3 py-2 text-right font-mono whitespace-nowrap tabular-nums", r.latency_p50 === latBest ? "text-fg" : "text-muted")}>{ms(r.latency_p50)}</td>
              <td className="px-3 py-2 text-right font-mono whitespace-nowrap text-muted tabular-nums">{pct(r.failure_rate)}</td>
              <td className={cn("px-4 py-2 text-right font-mono whitespace-nowrap tabular-nums", r.cost_total === costBest ? "text-fg" : "text-muted")}>{usd(r.cost_total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RerunDialog({ experiment, datasetId, onClose }: { experiment: ExperimentDetail; datasetId?: string; onClose: () => void }) {
  const qc = useQueryClient();
  const router = useRouter();
  const prompts = useQuery({ queryKey: useProjectKey("prompts", "", null), queryFn: () => get<Prompt[]>("/prompts") });
  const dataset = useQuery({ queryKey: useProjectKey("dataset", datasetId), queryFn: () => get<DatasetDetail>(`/datasets/${datasetId}`), enabled: !!datasetId });
  const [latestPrompts, setLatestPrompts] = React.useState(true);
  const [datasetVersion, setDatasetVersion] = React.useState("");
  const [usePrevious, setUsePrevious] = React.useState(true);

  // Map each prompt in the recipe to its currently active version (by prompt name from the latest run).
  const latestRun = experiment.runs[0];
  const recipeVersions = ((experiment.configuration as { prompt_version_ids?: string[] }).prompt_version_ids ?? []) as string[];
  const nameByVersion = new Map((latestRun?.variants ?? []).map((v) => [String(v.prompt_version_id), String(v.prompt_name)]));
  const upgraded = recipeVersions.map((pv) => prompts.data?.find((p) => p.name === nameByVersion.get(pv))?.active_version_id ?? pv);
  const changes = recipeVersions.filter((pv, i) => upgraded[i] !== pv).length;

  const run = useMutation({
    mutationFn: () =>
      post<Evaluation>(`/experiments/${experiment.id}/runs`, {
        prompt_version_ids: latestPrompts && recipeVersions.length ? upgraded : null,
        dataset_version: datasetVersion ? Number(datasetVersion) : null,
        use_previous_as_baseline: usePrevious,
      }),
    onSuccess: (r) => {
      toast.success("Run started");
      qc.invalidateQueries({ queryKey: ["experiment"] });
      qc.invalidateQueries({ queryKey: ["evaluations"] });
      onClose();
      router.push(`/evaluations/${r.id}`);
    },
    onError: (e) => toastError(e),
  });

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Run the experiment again" description="Same models and metrics. Choose what changes in this run.">
        <div className="grid gap-4">
          {recipeVersions.length > 0 && (
            <label className="flex items-start gap-2 text-sm">
              <Switch checked={latestPrompts} onCheckedChange={setLatestPrompts} className="mt-0.5" />
              <span>
                Use the currently active prompt versions
                <span className="block text-xs text-subtle">{prompts.isLoading ? "Checking prompts…" : changes ? `${changes} prompt${changes === 1 ? " has" : "s have"} a newer active version` : "No newer prompt versions since the last run"}</span>
              </span>
            </label>
          )}
          <Field label="Dataset version">
            <NativeSelect value={datasetVersion} onChange={(e) => setDatasetVersion(e.target.value)}>
              <option value="">Same as the recipe (latest when not pinned)</option>
              {dataset.data?.versions.map((v) => (
                <option key={v.id} value={v.version_number}>
                  v{v.version_number} · {v.record_count} records
                </option>
              ))}
            </NativeSelect>
          </Field>
          {!experiment.baseline_run_id && (
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={usePrevious} onCheckedChange={setUsePrevious} /> Compare with the previous completed run
            </label>
          )}
          {experiment.baseline_run_id && <p className="text-xs text-subtle">This run is compared with the pinned baseline.</p>}
          <p className="text-xs text-subtle">
            Recipe: <Mono>{((experiment.configuration as { targets?: unknown[] }).targets ?? []).length}</Mono> models × <Mono>{Math.max(1, recipeVersions.length)}</Mono> prompts.
          </p>
          <DialogFooter>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" loading={run.isPending} onClick={() => run.mutate()}>
              <Play /> Start run
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}
