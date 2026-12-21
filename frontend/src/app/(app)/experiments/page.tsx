"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Beaker, Plus } from "lucide-react";
import { useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, PageHeader, SimulatedBadge, StatusBadge, toastError } from "@/components/common";
import { DataTable, type Column } from "@/components/data-table";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge, Panel, Switch } from "@/components/ui/primitives";
import { get, post } from "@/lib/api/client";
import type { Evaluation, EvaluationDetail, Experiment, ExperimentDetail, Page } from "@/lib/api/types";
import { ago, num } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

export default function ExperimentsPage() {
  const { can } = useWorkspace();
  const [creating, setCreating] = React.useState(false);
  const experiments = useQuery({ queryKey: useProjectKey("experiments", "all"), queryFn: () => get<Page<Experiment>>("/experiments", { page_size: 100 }) });

  const columns: Column<Experiment>[] = [
    {
      accessorKey: "name",
      header: "Experiment",
      cell: ({ row }) => (
        <span className="block min-w-0">
          <span className="block font-medium">{row.original.name}</span>
          {row.original.description && <span className="line-clamp-1 max-w-xl text-xs text-subtle">{row.original.description}</span>}
        </span>
      ),
    },
    { accessorKey: "run_count", header: "Runs", meta: { align: "right" }, cell: ({ getValue }) => <span className="font-mono tabular-nums">{num(getValue() as number)}</span> },
    {
      id: "latest",
      header: "Latest run",
      cell: ({ row }) => {
        const r = row.original.latest_run;
        if (!r) return <span className="text-xs text-subtle">No runs yet</span>;
        return (
          <span className="flex flex-wrap items-center gap-1.5">
            <StatusBadge status={r.status} />
            {r.regressed === true && <Badge tone="crit">regressed</Badge>}
            {r.regressed === false && <Badge tone="good">no regression</Badge>}
            {r.is_simulated && <SimulatedBadge />}
            <span className="text-xs text-subtle">{ago(r.created_at)}</span>
          </span>
        );
      },
    },
    { id: "baseline", header: "Baseline", cell: ({ row }) => (row.original.baseline_run_id ? <Badge>pinned</Badge> : <span className="text-xs text-subtle">previous run</span>) },
    { accessorKey: "updated_at", header: "Updated", meta: { align: "right" }, cell: ({ getValue }) => <span className="text-xs text-subtle">{ago(getValue() as string)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Experiments"
        description="A fixed evaluation recipe you run repeatedly. Each new run is compared with a baseline, so prompt and model changes show up as regressions or wins."
        actions={
          can("experiments:write") && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Plus /> New experiment
            </Button>
          )
        }
      />
      <Panel>
        {experiments.isLoading ? (
          <LoadingRows rows={5} />
        ) : experiments.isError ? (
          <ErrorState error={experiments.error} onRetry={() => experiments.refetch()} />
        ) : !experiments.data?.items.length ? (
          <EmptyState
            icon={Beaker}
            title="No experiments yet"
            description="Start from an evaluation run you like: the experiment keeps its dataset, prompts, models and metrics so you can re-run it after every change."
            action={
              can("experiments:write") ? (
                <Button variant="primary" onClick={() => setCreating(true)}>
                  <Plus /> New experiment
                </Button>
              ) : undefined
            }
          />
        ) : (
          <DataTable columns={columns} data={experiments.data.items} getRowId={(x) => x.id} rowHref={(x) => `/experiments/${x.id}`} />
        )}
      </Panel>
      {creating && <NewExperimentDialog onClose={() => setCreating(false)} />}
    </>
  );
}

type RunConfig = {
  dataset?: { dataset_id: string; version_number: number };
  variants?: { provider_connection_id: string; model: string; prompt_version_id: string | null; generation?: { temperature?: number } }[];
  metrics?: { name: string; params?: Record<string, unknown>; threshold?: number | null; weight?: number | null }[];
  judge?: { provider_connection_id: string; model: string; criteria?: string | null } | null;
  concurrency?: number;
  max_records?: number | null;
  regression?: Record<string, unknown>;
};

/** Turn a run's stored configuration back into an experiment recipe. */
function recipeFromRun(cfg: RunConfig) {
  const variants = cfg.variants ?? [];
  const targets = [...new Map(variants.map((v) => [`${v.provider_connection_id}::${v.model}`, { provider_connection_id: v.provider_connection_id, model: v.model }])).values()];
  const prompts = [...new Set(variants.map((v) => v.prompt_version_id).filter(Boolean))] as string[];
  return {
    dataset_id: cfg.dataset!.dataset_id,
    dataset_version: null,
    prompt_version_ids: prompts,
    targets,
    metrics: (cfg.metrics ?? []).map((m) => ({ name: m.name, params: m.params ?? {}, threshold: m.threshold ?? null, weight: m.weight ?? null })),
    judge: cfg.judge ? { provider_connection_id: cfg.judge.provider_connection_id, model: cfg.judge.model, criteria: cfg.judge.criteria ?? null } : null,
    concurrency: cfg.concurrency ?? 4,
    max_records: cfg.max_records ?? null,
    regression: cfg.regression ?? {},
  };
}

function NewExperimentDialog({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const qc = useQueryClient();
  const runs = useQuery({ queryKey: useProjectKey("evaluations", "templates"), queryFn: () => get<Page<Evaluation>>("/evaluations", { status: "completed", page_size: 100 }) });
  const [runId, setRunId] = React.useState("");
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [runNow, setRunNow] = React.useState(true);
  const template = runId || runs.data?.items[0]?.id || "";

  const create = useMutation({
    mutationFn: async () => {
      const run = await get<EvaluationDetail>(`/evaluations/${template}`);
      const cfg = run.configuration as RunConfig;
      if (!cfg.dataset?.dataset_id) throw new Error("That run's dataset was deleted; choose another run.");
      return post<ExperimentDetail>("/experiments", { name: name.trim(), description, configuration: recipeFromRun(cfg), run_now: runNow });
    },
    onSuccess: (x) => {
      toast.success(runNow ? "Experiment created; first run started" : "Experiment created");
      qc.invalidateQueries({ queryKey: ["experiments"] });
      router.push(`/experiments/${x.id}`);
    },
    onError: (e) => toastError(e),
  });

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="New experiment" description="Copies the dataset, prompts, models and metrics of an evaluation run. Re-run it after each change to compare against the baseline.">
        {runs.data && !runs.data.items.length ? (
          <p className="text-sm text-subtle">Complete an evaluation run first; experiments start from a run&apos;s configuration.</p>
        ) : (
          <form
            className="grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim() && template) create.mutate();
            }}
          >
            <Field label="Name">
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Support answer quality" maxLength={160} autoFocus required />
            </Field>
            <Field label="Description">
              <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2} placeholder="What you're trying to improve" />
            </Field>
            <Field label="Start from run">
              <NativeSelect value={template} onChange={(e) => setRunId(e.target.value)}>
                {runs.data?.items.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.dataset_name ?? "deleted dataset"}, {r.variants.length} variants)
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={runNow} onCheckedChange={setRunNow} /> Run it now
            </label>
            <DialogFooter>
              <Button type="button" variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" loading={create.isPending} disabled={!name.trim() || !template}>
                Create experiment
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
