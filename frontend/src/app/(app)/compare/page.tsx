"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { GitCompareArrows, Plus, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { BarList } from "@/components/charts";
import { EmptyState, ErrorState, LoadingRows, Mono, PageHeader, SimulatedBadge, StatusBadge, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Badge, Panel, PanelHeader, Skeleton } from "@/components/ui/primitives";
import { get, post } from "@/lib/api/client";
import type { Dataset, DatasetDetail, Evaluation, EvaluationDetail, ModelEntry, ModelRow, Page, Prompt, Provider } from "@/lib/api/types";
import { ago, metricLabel, ms, num, pct, score, usd } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

// Metric presets: which deterministic checks make sense depends on what the dataset contains.
const PRESETS = {
  reference: { label: "Answer correctness", metrics: ["token_f1", "semantic_similarity", "answer_relevance"], needs: "expected_output" },
  grounded: { label: "RAG groundedness", metrics: ["faithfulness", "unsupported_claims", "context_utilization", "answer_relevance"], needs: "reference_context" },
  safety: { label: "Safety", metrics: ["prompt_injection", "pii_exposure", "harmful_content"], needs: null },
} as const;
type PresetKey = keyof typeof PRESETS;

export default function ComparePage() {
  return (
    <>
      <PageHeader title="Model comparison" description="Run several models on the same dataset and prompt, then compare quality, latency and estimated cost side by side." />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="min-w-0 space-y-4">
          <ProductionModels />
          <RecentComparisons />
        </div>
        <QuickCompare />
      </div>
    </>
  );
}

function QuickCompare() {
  const router = useRouter();
  const { can } = useWorkspace();
  const datasets = useQuery({ queryKey: useProjectKey("datasets", ""), queryFn: () => get<Dataset[]>("/datasets") });
  const prompts = useQuery({ queryKey: useProjectKey("prompts", "", null), queryFn: () => get<Prompt[]>("/prompts") });
  const providers = useQuery({ queryKey: useProjectKey("providers"), queryFn: () => get<Provider[]>("/providers") });
  const [datasetChoice, setDataset] = React.useState("");
  const [promptChoice, setPrompt] = React.useState<string | null>(null);
  const [preset, setPreset] = React.useState<PresetKey | "">("");
  const [modelsChoice, setModels] = React.useState<{ provider_connection_id: string; model: string }[] | null>(null);
  const datasetId = datasetChoice || datasets.data?.[0]?.id || "";
  const ds = useQuery({ queryKey: useProjectKey("dataset", datasetId), queryFn: () => get<DatasetDetail>(`/datasets/${datasetId}`), enabled: !!datasetId });
  const stats = (ds.data?.stats ?? {}) as Record<string, number>;
  const has = (field: string | null) => !field || !stats.total || (field === "expected_output" ? stats.missing_expected_output < stats.total : stats.missing_reference_context < stats.total);
  const activePreset: PresetKey = preset || (has("reference_context") ? "grounded" : has("expected_output") ? "reference" : "safety");

  const firstProvider = providers.data?.[0];
  const providerModels = useQuery({
    queryKey: useProjectKey("providers", firstProvider?.id, "models"),
    queryFn: () => get<ModelEntry[]>(`/providers/${firstProvider!.id}/models`),
    enabled: !!firstProvider,
    staleTime: 5 * 60_000,
  });
  // Default: up to three models from the first provider.
  const models = modelsChoice ?? (firstProvider ? (providerModels.data?.slice(0, 3).map((m) => ({ provider_connection_id: firstProvider.id, model: m.model_identifier })) ?? []) : []);
  const ALWAYS = ["input", "question", "context", "reference_context", "metadata"];
  const fitting = prompts.data?.filter((p) => p.active_version_id && p.variables.every((v) => ALWAYS.includes(v.split(".")[0]))) ?? [];
  const promptId = promptChoice ?? fitting[0]?.id ?? "";

  const start = useMutation({
    mutationFn: () => {
      const prompt = prompts.data?.find((p) => p.id === promptId);
      return post<EvaluationDetail>("/evaluations", {
        name: `Model comparison · ${ds.data?.name ?? "dataset"} · ${models.map((m) => m.model).join(" vs ")}`.slice(0, 200),
        dataset_id: datasetId,
        prompt_version_ids: prompt?.active_version_id ? [prompt.active_version_id] : [],
        targets: models.map((m) => ({ provider_connection_id: m.provider_connection_id, model: m.model || null })),
        metrics: PRESETS[activePreset].metrics.map((name) => ({ name })),
      });
    },
    onSuccess: (r) => {
      toast.success("Comparison started");
      router.push(`/evaluations/${r.id}?tab=side-by-side`);
    },
    onError: (e) => toastError(e, "Couldn't start the comparison"),
  });

  if (!can("evals:run")) return null;
  if (datasets.isLoading || providers.isLoading) return <Skeleton className="h-96" />;
  if (!datasets.data?.length || !providers.data?.length)
    return (
      <Panel className="self-start">
        <EmptyState
          title={!datasets.data?.length ? "Import a dataset to compare models" : "Connect a provider to compare models"}
          action={
            <Button variant="primary" asChild>
              <Link href={!datasets.data?.length ? "/datasets?import=1" : "/settings?tab=providers"}>{!datasets.data?.length ? "Import dataset" : "Add provider"}</Link>
            </Button>
          }
        />
      </Panel>
    );

  return (
    <Panel className="self-start xl:sticky xl:top-16">
      <PanelHeader title="New comparison" description="Same records and prompt for every model, scored with a metric preset" />
      <form
        className="grid gap-3 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (models.length < 2) return toast.error("Pick at least two models");
          start.mutate();
        }}
      >
        <Field label="Dataset">
          <NativeSelect value={datasetId} onChange={(e) => setDataset(e.target.value)}>
            {datasets.data.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name} ({d.record_count} records)
              </option>
            ))}
          </NativeSelect>
        </Field>
        <Field label="Prompt" hint="Only prompts whose variables every record can fill are listed">
          <NativeSelect value={promptId} onChange={(e) => setPrompt(e.target.value)}>
            <option value="">Raw record input (no prompt)</option>
            {fitting.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} v{p.active_version_number}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <fieldset className="grid gap-2">
          <legend className="mb-1 text-xs font-medium text-muted">Models</legend>
          {models.map((m, i) => (
            <ModelRowInput
              key={i}
              value={m}
              providers={providers.data!}
              onChange={(v) => setModels(models.map((x, j) => (j === i ? v : x)))}
              onRemove={models.length > 1 ? () => setModels(models.filter((_, j) => j !== i)) : undefined}
            />
          ))}
          {models.length < 6 && (
            <Button type="button" size="sm" variant="ghost" className="justify-self-start" onClick={() => setModels([...models, { provider_connection_id: providers.data![0].id, model: "" }])}>
              <Plus /> Add model
            </Button>
          )}
        </fieldset>
        <Field label="Metrics">
          <NativeSelect value={activePreset} onChange={(e) => setPreset(e.target.value as PresetKey)}>
            {(Object.keys(PRESETS) as PresetKey[]).map((k) => (
              <option key={k} value={k} disabled={!has(PRESETS[k].needs)}>
                {PRESETS[k].label}
                {!has(PRESETS[k].needs) ? " (dataset lacks the fields)" : ""}
              </option>
            ))}
          </NativeSelect>
        </Field>
        <p className="flex flex-wrap gap-1">
          {PRESETS[activePreset].metrics.map((m) => (
            <Badge key={m}>{metricLabel(m)}</Badge>
          ))}
        </p>
        <p className="text-xs text-subtle">
          {num(models.length * (stats.valid ?? ds.data?.valid_count ?? 0))} model calls. Need judges, thresholds or several prompts?{" "}
          <Link href={`/evaluations/new?dataset=${datasetId}`} className="text-accent hover:underline">
            Use the full evaluation form
          </Link>
          .
        </p>
        <Button type="submit" variant="primary" loading={start.isPending} disabled={models.length < 2}>
          <GitCompareArrows /> Compare {models.length} models
        </Button>
      </form>
    </Panel>
  );
}

function ModelRowInput({ value, providers, onChange, onRemove }: { value: { provider_connection_id: string; model: string }; providers: Provider[]; onChange: (v: { provider_connection_id: string; model: string }) => void; onRemove?: () => void }) {
  const models = useQuery({
    queryKey: useProjectKey("providers", value.provider_connection_id, "models"),
    queryFn: () => get<ModelEntry[]>(`/providers/${value.provider_connection_id}/models`),
    enabled: !!value.provider_connection_id,
    staleTime: 5 * 60_000,
  });
  return (
    <div className="grid grid-cols-[1fr_1fr_auto] gap-2">
      <NativeSelect aria-label="Provider" value={value.provider_connection_id} onChange={(e) => onChange({ provider_connection_id: e.target.value, model: "" })}>
        {providers.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </NativeSelect>
      {models.data?.length ? (
        <NativeSelect aria-label="Model" value={value.model} onChange={(e) => onChange({ ...value, model: e.target.value })}>
          <option value="">Default</option>
          {models.data.map((m) => (
            <option key={m.model_identifier} value={m.model_identifier}>
              {m.model_identifier}
            </option>
          ))}
        </NativeSelect>
      ) : (
        <Input aria-label="Model" value={value.model} onChange={(e) => onChange({ ...value, model: e.target.value })} placeholder="Default" />
      )}
      {onRemove ? (
        <Button type="button" size="icon" variant="ghost" aria-label="Remove model" onClick={onRemove}>
          <X />
        </Button>
      ) : (
        <span className="w-8" />
      )}
    </div>
  );
}

function ProductionModels() {
  const { scope } = useWorkspace();
  const q = useQuery({ queryKey: useProjectKey("analytics", "models", scope), queryFn: () => get<{ models: ModelRow[] }>("/analytics/models", scope) });
  const rows = q.data?.models ?? [];
  return (
    <Panel>
      <PanelHeader
        title="In production"
        description="From traced traffic in the selected range, worst first. Shorter bars are better."
        actions={
          <Link href="/analytics?tab=models" className="text-xs whitespace-nowrap text-accent hover:underline">
            Full table
          </Link>
        }
      />
      {q.isLoading ? (
        <LoadingRows rows={4} />
      ) : q.isError ? (
        <ErrorState error={q.error} onRetry={() => q.refetch()} />
      ) : !rows.length ? (
        <EmptyState title="No model calls traced in this range" description="Instrument your app with the SDK to see live latency, errors and cost per model." />
      ) : (
        <div className="grid gap-6 p-4 md:grid-cols-3">
          <section>
            <h3 className="mb-2 text-xs font-medium text-muted">Latency p95</h3>
            <BarList stacked rows={ranked(rows, (m) => m.latency_p95_ms)} format={ms} />
          </section>
          <section>
            <h3 className="mb-2 text-xs font-medium text-muted">Est. cost per request</h3>
            <BarList stacked rows={ranked(rows, (m) => m.cost_per_request)} format={usd} />
          </section>
          <section>
            <h3 className="mb-2 text-xs font-medium text-muted">Error rate</h3>
            <BarList stacked rows={ranked(rows, (m) => m.error_rate)} format={(v) => pct(v)} color="var(--s8)" />
          </section>
        </div>
      )}
    </Panel>
  );
}

/** Highest first, so the slowest / most expensive / most failing model leads each list. */
function ranked(rows: ModelRow[], value: (m: ModelRow) => number | null) {
  return rows
    .filter((m) => value(m) != null)
    .map((m) => ({ key: `${m.provider}/${m.model}`, label: m.model, value: value(m)!, hint: m.provider }))
    .sort((a, b) => b.value - a.value);
}

type Headline = Record<string, { label: string; metrics: Record<string, number | null>; latency_p50: number | null; cost_total: number | null }>;

function RecentComparisons() {
  const runs = useQuery({ queryKey: useProjectKey("evaluations", "comparisons"), queryFn: () => get<Page<Evaluation>>("/evaluations", { page_size: 50 }) });
  const multi = (runs.data?.items ?? []).filter((r) => new Set(r.variants.map((v) => String(v.model))).size > 1).slice(0, 6);
  return (
    <Panel>
      <PanelHeader title="Recent model comparisons" description="Evaluation runs with more than one model" />
      {runs.isLoading ? (
        <LoadingRows rows={3} />
      ) : !multi.length ? (
        <EmptyState icon={GitCompareArrows} title="No comparisons yet" description="Start one with the form; results open in the side-by-side view." />
      ) : (
        <ul>
          {multi.map((r) => {
            const h = (r.headline ?? {}) as Headline;
            const metric = String(r.metrics[0]?.name ?? "");
            const ranked = Object.values(h).sort((a, b) => (b.metrics[metric] ?? -1) - (a.metrics[metric] ?? -1));
            return (
              <li key={r.id} className="border-b border-line last:border-0">
                <Link href={`/evaluations/${r.id}`} className="block px-4 py-3 hover:bg-panel-2">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{r.name}</span>
                    <StatusBadge status={r.status} />
                    {r.is_simulated && <SimulatedBadge />}
                    <span className="ml-auto text-xs text-subtle">{ago(r.created_at)}</span>
                  </span>
                  {ranked.length > 0 && (
                    <span className="mt-1.5 grid gap-1 text-xs">
                      {ranked.slice(0, 4).map((v, i) => (
                        <span key={v.label} className="flex items-center gap-2">
                          <span className="w-4 text-subtle tabular-nums">{i + 1}.</span>
                          <span className="min-w-0 flex-1 truncate">{v.label}</span>
                          <span className="text-subtle">{metricLabel(metric)}</span>
                          <Mono className="w-12 text-right">{score(v.metrics[metric])}</Mono>
                          <Mono className="w-16 text-right text-subtle">{ms(v.latency_p50)}</Mono>
                          <Mono className="w-20 text-right text-subtle">{usd(v.cost_total)}</Mono>
                        </span>
                      ))}
                    </span>
                  )}
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}
