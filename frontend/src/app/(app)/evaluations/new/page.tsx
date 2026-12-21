"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Plus, X } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, Mono, PageHeader, toastError } from "@/components/common";
import { useCrumb } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Badge, Checkbox, Panel, PanelHeader, Skeleton } from "@/components/ui/primitives";
import { ApiError, get, post } from "@/lib/api/client";
import type { DatasetDetail, Dataset, Evaluation, EvaluationDetail, Experiment, MetricInfo, ModelEntry, Page, Prompt, PromptVersion, Provider } from "@/lib/api/types";
import { metricLabel, num } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

type Target = { provider_connection_id: string; model: string; temperature: string };
type PromptPick = { prompt_id: string; version_id: string };
type MetricPick = { threshold: string; params: Record<string, string> };

const FAMILY_ORDER = ["correctness", "groundedness", "relevance", "retrieval", "structure", "safety", "performance", "judge", "custom"];
const FAMILY_LABEL: Record<string, string> = {
  correctness: "Correctness",
  groundedness: "Groundedness",
  relevance: "Relevance",
  retrieval: "Retrieval",
  structure: "Structure",
  safety: "Safety",
  performance: "Performance",
  judge: "LLM judge",
  custom: "Custom (plugins)",
};
// Parameters exposed in the form, per metric. Values are sent as typed JSON.
const PARAMS: Record<string, { key: string; label: string; type: "number" | "text" | "json" | "list" | "bool"; placeholder?: string }[]> = {
  exact_match: [{ key: "strict", label: "Case and whitespace sensitive", type: "bool" }],
  ndcg_at_k: [{ key: "k", label: "k", type: "number" }],
  precision_at_k: [{ key: "k", label: "k", type: "number" }],
  recall_at_k: [{ key: "k", label: "k", type: "number" }],
  latency_budget: [{ key: "budget_ms", label: "Budget (ms)", type: "number" }],
  regex_match: [{ key: "pattern", label: "Pattern", type: "text", placeholder: "^\\{.*\\}$" }],
  required_keywords: [{ key: "keywords", label: "Keywords (comma separated)", type: "list", placeholder: "refund, 30 days" }],
  json_schema: [{ key: "schema", label: "JSON schema", type: "json", placeholder: '{"type": "object", "required": ["answer"]}' }],
  faithfulness: [{ key: "support_threshold", label: "Claim support threshold", type: "number" }],
};

export default function NewEvaluationPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <NewEvaluation />
    </React.Suspense>
  );
}

function NewEvaluation() {
  const params = useSearchParams();
  const router = useRouter();
  const { can } = useWorkspace();
  useCrumb("New evaluation");

  const datasets = useQuery({ queryKey: useProjectKey("datasets", ""), queryFn: () => get<Dataset[]>("/datasets") });
  const prompts = useQuery({ queryKey: useProjectKey("prompts", "", null), queryFn: () => get<Prompt[]>("/prompts") });
  const providers = useQuery({ queryKey: useProjectKey("providers"), queryFn: () => get<Provider[]>("/providers") });
  const catalog = useQuery({ queryKey: ["metrics-catalog"], queryFn: () => get<MetricInfo[]>("/metrics", undefined, { project: false }), staleTime: 10 * 60_000 });
  const experiments = useQuery({ queryKey: useProjectKey("experiments", "all"), queryFn: () => get<Page<Experiment>>("/experiments", { page_size: 100 }) });

  const [name, setName] = React.useState("");
  const [datasetChoice, setDatasetId] = React.useState(params.get("dataset") ?? "");
  const [datasetVersion, setDatasetVersion] = React.useState(params.get("version") ?? "");
  const [usePromptsChoice, setUsePrompts] = React.useState<boolean | null>(params.get("prompt") ? true : null);
  const [picksChoice, setPromptPicks] = React.useState<PromptPick[] | null>(params.get("prompt") ? [{ prompt_id: params.get("prompt")!, version_id: "" }] : null);
  const [targetsChoice, setTargets] = React.useState<Target[] | null>(null);
  const [metrics, setMetrics] = React.useState<Record<string, MetricPick>>({});
  const [judge, setJudge] = React.useState({ provider_connection_id: "", model: "", criteria: "" });
  const [concurrency, setConcurrency] = React.useState("4");
  const [maxRecords, setMaxRecords] = React.useState("");
  const [experimentId, setExperimentId] = React.useState(params.get("experiment") ?? "");
  const [baselineId, setBaselineId] = React.useState(params.get("baseline") ?? "");
  const [regAbs, setRegAbs] = React.useState("0.05");
  const [regPct, setRegPct] = React.useState("10");
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  // Defaults derived from loaded data until the user makes a choice.
  const datasetId = datasetChoice || datasets.data?.[0]?.id || "";
  const targets: Target[] = targetsChoice ?? (providers.data?.[0] ? [{ provider_connection_id: providers.data[0].id, model: providers.data[0].default_model ?? "", temperature: "" }] : []);
  // Prefer a prompt any record can fill ({{input}}, {{question}}, {{context}} always exist); otherwise raw input.
  const fittingPrompt = React.useMemo(() => {
    const ALWAYS = ["input", "question", "context", "reference_context", "metadata"];
    return prompts.data?.find((p) => p.active_version_id && p.variables.every((v) => ALWAYS.includes(v.split(".")[0])));
  }, [prompts.data]);
  const promptPicks: PromptPick[] = picksChoice ?? (fittingPrompt ? [{ prompt_id: fittingPrompt.id, version_id: "" }] : prompts.data?.[0] ? [{ prompt_id: prompts.data[0].id, version_id: "" }] : []);
  const usePrompts = usePromptsChoice ?? !!fittingPrompt;

  const dataset = useQuery({ queryKey: useProjectKey("dataset", datasetId), queryFn: () => get<DatasetDetail>(`/datasets/${datasetId}`), enabled: !!datasetId });
  const version = dataset.data?.versions.find((v) => String(v.version_number) === datasetVersion) ?? dataset.data?.versions[0];
  const stats = (version?.stats ?? {}) as Record<string, number>;
  const baselines = useQuery({
    queryKey: useProjectKey("evaluations", "baselines", datasetId),
    queryFn: () => get<Page<Evaluation>>("/evaluations", { dataset_id: datasetId, status: "completed", page_size: 100 }),
    enabled: !!datasetId,
  });

  // Metric availability against the chosen dataset version.
  const coverage = (requires: string[]): string | null => {
    if (!stats.total) return null;
    for (const r of requires) {
      if (r === "expected_output" && stats.missing_expected_output === stats.total) return "No records have an expected output";
      if (r === "reference_context" && stats.missing_reference_context === stats.total) return "No records have reference context";
    }
    return null;
  };

  const records = Math.min(stats.total ?? version?.record_count ?? 0, maxRecords ? Number(maxRecords) : Infinity);
  const variants = (usePrompts ? Math.max(1, promptPicks.length) : 1) * targets.length;
  const executions = records * variants;
  const selected = Object.keys(metrics);
  const allMock = targets.length > 0 && targets.every((t) => providers.data?.find((p) => p.id === t.provider_connection_id)?.provider === "mock");
  const needsJudge = selected.some((m) => catalog.data?.find((c) => c.name === m)?.needs_judge);

  const create = useMutation({
    mutationFn: () =>
      post<EvaluationDetail>("/evaluations", {
        name: name.trim() || `${dataset.data?.name ?? "Dataset"} · ${new Date().toLocaleString()}`,
        dataset_id: datasetId,
        dataset_version: version?.version_number ?? null,
        prompt_version_ids: usePrompts ? promptPicks.map((p) => p.version_id || prompts.data?.find((x) => x.id === p.prompt_id)?.active_version_id).filter(Boolean) : [],
        targets: targets.map((t) => ({ provider_connection_id: t.provider_connection_id, model: t.model || null, temperature: t.temperature === "" ? null : Number(t.temperature) })),
        metrics: selected.map((m) => ({ name: m, threshold: metrics[m].threshold === "" ? null : Number(metrics[m].threshold), params: typedParams(m, metrics[m].params) })),
        judge: needsJudge ? { provider_connection_id: judge.provider_connection_id, model: judge.model || null, criteria: judge.criteria || null } : null,
        concurrency: Number(concurrency),
        max_records: maxRecords ? Number(maxRecords) : null,
        experiment_id: experimentId || null,
        baseline_run_id: baselineId || null,
        regression: { absolute: Number(regAbs), percentage: Number(regPct) },
      }),
    onSuccess: (run) => {
      toast.success("Evaluation started");
      router.push(`/evaluations/${run.id}`);
    },
    onError: (e) => {
      if (e instanceof ApiError) setErrors(e.fieldErrors);
      toastError(e, "Couldn't start the evaluation");
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!datasetId) errs.dataset = "Choose a dataset";
    if (!targets.length) errs.targets = "Add at least one model";
    if (!selected.length) errs.metrics = "Choose at least one metric";
    if (needsJudge && !judge.provider_connection_id) errs.judge = "The LLM judge needs a provider";
    for (const m of selected) {
      for (const p of PARAMS[m] ?? []) {
        const v = metrics[m].params[p.key];
        if (p.type === "json" && v) {
          try {
            JSON.parse(v);
          } catch {
            errs[`param:${m}`] = `${metricLabel(m)}: ${p.label} must be valid JSON`;
          }
        }
      }
      if (m === "regex_match" && !metrics[m].params.pattern) errs[`param:${m}`] = "Regex match needs a pattern";
    }
    setErrors(errs);
    if (Object.keys(errs).length) {
      toast.error(Object.values(errs)[0]);
      return;
    }
    create.mutate();
  };

  if (!can("evals:run"))
    return (
      <Panel>
        <EmptyState title="You don't have permission to run evaluations" description="Ask a project admin for the developer role." />
      </Panel>
    );
  if (datasets.data && !datasets.data.length)
    return (
      <Panel>
        <EmptyState
          title="Import a dataset first"
          description="Evaluations run over the records of a dataset."
          action={
            <Button variant="primary" asChild>
              <Link href="/datasets?import=1">Import dataset</Link>
            </Button>
          }
        />
      </Panel>
    );
  if (providers.data && !providers.data.length)
    return (
      <Panel>
        <EmptyState
          title="Connect a model provider first"
          description="Add OpenAI, Anthropic, Gemini, Ollama, an OpenAI-compatible endpoint, or the offline mock provider."
          action={
            <Button variant="primary" asChild>
              <Link href="/settings?tab=providers">Add provider</Link>
            </Button>
          }
        />
      </Panel>
    );

  const families = FAMILY_ORDER.filter((f) => catalog.data?.some((m) => m.family === f));

  return (
    <form onSubmit={submit} noValidate>
      <Link href="/evaluations" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
        <ArrowLeft className="size-3" /> Evaluations
      </Link>
      <PageHeader title="New evaluation" description="Every combination of prompt version and model is a variant. Each variant runs over every record and is scored by the metrics you pick." />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_300px]">
        <div className="space-y-4">
          <Step n={1} title="Dataset">
            <div className="grid gap-3 sm:grid-cols-[1fr_140px]">
              <Field label="Dataset" error={errors.dataset}>
                <NativeSelect
                  value={datasetId}
                  onChange={(e) => {
                    setDatasetId(e.target.value);
                    setDatasetVersion("");
                    setBaselineId("");
                  }}
                >
                  {datasets.data?.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Version">
                <NativeSelect value={version?.version_number ?? ""} onChange={(e) => setDatasetVersion(e.target.value)}>
                  {dataset.data?.versions.map((v) => (
                    <option key={v.id} value={v.version_number}>
                      v{v.version_number} · {v.record_count}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            </div>
            {version && (
              <p className="mt-2 text-xs text-subtle">
                {num(stats.total)} records · {num(stats.total - (stats.missing_expected_output ?? 0))} with expected output · {num(stats.total - (stats.missing_reference_context ?? 0))} with reference context
                {stats.invalid ? ` · ${stats.invalid} invalid (skipped)` : ""}
              </p>
            )}
            <Field label="Run name" className="mt-3">
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={dataset.data ? `${dataset.data.name} · ${new Date().toLocaleDateString()}` : "Run name"} maxLength={200} />
            </Field>
          </Step>

          <Step n={2} title="Prompts" description="Each record is rendered into the prompt's {{variables}}. Without a prompt, the record input is sent as the user message.">
            <div className="mb-3 flex gap-4 text-sm" role="radiogroup" aria-label="Prompt mode">
              <label className="flex items-center gap-2">
                <input type="radio" checked={usePrompts} onChange={() => setUsePrompts(true)} className="accent-[var(--accent)]" disabled={!prompts.data?.length} /> Prompt versions
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" checked={!usePrompts} onChange={() => setUsePrompts(false)} className="accent-[var(--accent)]" /> Raw record input
              </label>
            </div>
            {usePrompts && (
              <div className="grid gap-2">
                {promptPicks.map((p, i) => (
                  <PromptRow
                    key={i}
                    pick={p}
                    prompts={prompts.data ?? []}
                    onChange={(np) => setPromptPicks(promptPicks.map((x, j) => (j === i ? np : x)))}
                    onRemove={promptPicks.length > 1 ? () => setPromptPicks(promptPicks.filter((_, j) => j !== i)) : undefined}
                  />
                ))}
                <p className="text-xs text-subtle">
                  Record fields map to variables by name. Every record also provides <Mono>{"{{input}}"}</Mono>, <Mono>{"{{question}}"}</Mono> and <Mono>{"{{context}}"}</Mono>.
                </p>
                {promptPicks.length < 6 && prompts.data?.length ? (
                  <Button type="button" size="sm" variant="ghost" className="justify-self-start" onClick={() => setPromptPicks([...promptPicks, { prompt_id: promptPicks.at(-1)?.prompt_id ?? prompts.data![0].id, version_id: "" }])}>
                    <Plus /> Compare another prompt version
                  </Button>
                ) : null}
              </div>
            )}
          </Step>

          <Step n={3} title="Models" description="Up to 6 models. Prompt temperature is used unless you override it here." error={errors.targets}>
            <div className="grid gap-2">
              {targets.map((t, i) => (
                <TargetRow
                  key={i}
                  target={t}
                  providers={providers.data ?? []}
                  onChange={(nt) => setTargets(targets.map((x, j) => (j === i ? nt : x)))}
                  onRemove={targets.length > 1 ? () => setTargets(targets.filter((_, j) => j !== i)) : undefined}
                />
              ))}
              {targets.length < 6 && providers.data?.length ? (
                <Button type="button" size="sm" variant="ghost" className="justify-self-start" onClick={() => setTargets([...targets, { provider_connection_id: providers.data![0].id, model: "", temperature: "" }])}>
                  <Plus /> Add model
                </Button>
              ) : null}
            </div>
          </Step>

          <Step n={4} title="Metrics" description="Scores are 0–1. A record passes a metric when its score reaches the threshold." error={errors.metrics}>
            {catalog.isLoading ? (
              <Skeleton className="h-64" />
            ) : (
              <div className="space-y-4">
                {families.map((f) => (
                  <fieldset key={f}>
                    <legend className="mb-1.5 text-xs font-medium text-muted">{FAMILY_LABEL[f] ?? f}</legend>
                    <div className="grid gap-1.5 md:grid-cols-2">
                      {catalog.data!.filter((m) => m.family === f).map((m) => {
                        const on = !!metrics[m.name];
                        const warn = coverage(m.requires);
                        return (
                          <div key={m.name} className={cn("rounded-md border px-3 py-2", on ? "border-accent/60 bg-accent-soft/40" : "border-line")}>
                            <label className="flex cursor-pointer items-start gap-2">
                              <Checkbox
                                checked={on}
                                className="mt-0.5"
                                onCheckedChange={(c) =>
                                  setMetrics((ms) => {
                                    const next = { ...ms };
                                    if (c) next[m.name] = { threshold: m.default_threshold == null ? "" : String(m.default_threshold), params: Object.fromEntries(Object.entries(m.default_params).map(([k, v]) => [k, String(v)])) };
                                    else delete next[m.name];
                                    return next;
                                  })
                                }
                              />
                              <span className="min-w-0">
                                <span className="flex items-center gap-1.5 text-sm font-medium">
                                  {metricLabel(m.name)}
                                  {warn && <AlertTriangle className="size-3.5 text-warn" aria-label={warn} />}
                                </span>
                                <span className="block text-xs text-subtle">{m.description}</span>
                                {warn && <span className="block text-xs text-warn">{warn}; it will be skipped.</span>}
                              </span>
                            </label>
                            {on && (
                              <div className="mt-2 grid grid-cols-2 gap-2 pl-6">
                                <Field label="Pass threshold">
                                  <Input type="number" step="0.05" min={0} max={1} value={metrics[m.name].threshold} onChange={(e) => setMetrics((ms) => ({ ...ms, [m.name]: { ...ms[m.name], threshold: e.target.value } }))} className="h-7" />
                                </Field>
                                {(PARAMS[m.name] ?? []).map((p) =>
                                  p.type === "bool" ? (
                                    <label key={p.key} className="flex items-end gap-2 pb-1 text-xs">
                                      <Checkbox checked={metrics[m.name].params[p.key] === "true"} onCheckedChange={(c) => setMetrics((ms) => ({ ...ms, [m.name]: { ...ms[m.name], params: { ...ms[m.name].params, [p.key]: String(!!c) } } }))} />
                                      {p.label}
                                    </label>
                                  ) : (
                                    <Field key={p.key} label={p.label} className={p.type === "json" ? "col-span-2" : undefined} error={p.type === "json" || p.key === "pattern" ? errors[`param:${m.name}`] : undefined}>
                                      {p.type === "json" ? (
                                        <Textarea value={metrics[m.name].params[p.key] ?? ""} rows={3} className="font-mono text-xs" placeholder={p.placeholder} onChange={(e) => setMetrics((ms) => ({ ...ms, [m.name]: { ...ms[m.name], params: { ...ms[m.name].params, [p.key]: e.target.value } } }))} />
                                      ) : (
                                        <Input value={metrics[m.name].params[p.key] ?? ""} className="h-7" placeholder={p.placeholder} type={p.type === "number" ? "number" : "text"} onChange={(e) => setMetrics((ms) => ({ ...ms, [m.name]: { ...ms[m.name], params: { ...ms[m.name].params, [p.key]: e.target.value } } }))} />
                                      )}
                                    </Field>
                                  ),
                                )}
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </fieldset>
                ))}
              </div>
            )}
            {needsJudge && (
              <div className="mt-4 rounded-md border border-line p-3">
                <p className="mb-2 text-sm font-medium">Judge model</p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <Field label="Provider" error={errors.judge}>
                    <NativeSelect value={judge.provider_connection_id} onChange={(e) => setJudge((j) => ({ ...j, provider_connection_id: e.target.value }))}>
                      <option value="">Choose…</option>
                      {providers.data?.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}
                        </option>
                      ))}
                    </NativeSelect>
                  </Field>
                  <Field label="Model" hint="Provider default if empty">
                    <Input value={judge.model} onChange={(e) => setJudge((j) => ({ ...j, model: e.target.value }))} />
                  </Field>
                  <Field label="Criteria" className="sm:col-span-2" hint="What the judge scores, in plain language">
                    <Textarea value={judge.criteria} onChange={(e) => setJudge((j) => ({ ...j, criteria: e.target.value }))} rows={2} placeholder="Is the answer correct, complete and grounded in the context?" />
                  </Field>
                </div>
                {providers.data?.find((p) => p.id === judge.provider_connection_id)?.provider === "mock" && (
                  <p className="mt-2 text-xs text-warn">The mock judge returns deterministic simulated scores. Use a real model for meaningful judgements.</p>
                )}
              </div>
            )}
          </Step>

          <Step n={5} title="Comparison and options">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Experiment" hint="Group this run with related runs">
                <NativeSelect value={experimentId} onChange={(e) => setExperimentId(e.target.value)}>
                  <option value="">None</option>
                  {experiments.data?.items.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Baseline run" hint="Flag regressions against a previous run on this dataset">
                <NativeSelect value={baselineId} onChange={(e) => setBaselineId(e.target.value)}>
                  <option value="">None (or the experiment&apos;s baseline)</option>
                  {baselines.data?.items.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Regression: absolute drop" hint="Mean score drop that counts as a regression">
                <Input type="number" step="0.01" min={0} max={1} value={regAbs} onChange={(e) => setRegAbs(e.target.value)} />
              </Field>
              <Field label="Regression: relative drop (%)">
                <Input type="number" min={0} max={100} value={regPct} onChange={(e) => setRegPct(e.target.value)} />
              </Field>
              <Field label="Concurrency" hint="Parallel model calls (1–16)">
                <Input type="number" min={1} max={16} value={concurrency} onChange={(e) => setConcurrency(e.target.value)} />
              </Field>
              <Field label="Record limit" hint="Run on the first N records only">
                <Input type="number" min={1} value={maxRecords} onChange={(e) => setMaxRecords(e.target.value)} placeholder="All records" />
              </Field>
            </div>
          </Step>
        </div>

        <Panel className="self-start xl:sticky xl:top-16">
          <PanelHeader title="Summary" />
          <dl className="grid grid-cols-2 gap-y-2 p-4 text-sm">
            <dt className="text-subtle">Records</dt>
            <dd className="text-right font-mono tabular-nums">{num(records)}</dd>
            <dt className="text-subtle">Variants</dt>
            <dd className="text-right font-mono tabular-nums">{variants}</dd>
            <dt className="text-subtle">Model calls</dt>
            <dd className="text-right font-mono tabular-nums">{num(executions)}</dd>
            <dt className="text-subtle">Metrics</dt>
            <dd className="text-right font-mono tabular-nums">{selected.length}</dd>
          </dl>
          {selected.length > 0 && (
            <div className="flex flex-wrap gap-1 px-4 pb-3">
              {selected.map((m) => (
                <Badge key={m}>{metricLabel(m)}</Badge>
              ))}
            </div>
          )}
          {allMock && <p className="mx-4 mb-3 rounded-md bg-warn-soft px-3 py-2 text-xs text-warn">All models are the offline mock provider. Results will be labelled simulated.</p>}
          {executions > 2000 && <p className="mx-4 mb-3 text-xs text-warn">This is a large run; consider a record limit while iterating.</p>}
          <div className="border-t border-line p-4">
            <Button type="submit" variant="primary" className="w-full" loading={create.isPending}>
              Start evaluation
            </Button>
          </div>
        </Panel>
      </div>
    </form>
  );
}

function typedParams(metric: string, raw: Record<string, string>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(raw)) {
    if (v === "") continue;
    const spec = PARAMS[metric]?.find((p) => p.key === k);
    const type = spec?.type ?? (v === "true" || v === "false" ? "bool" : Number.isNaN(Number(v)) ? "text" : "number");
    out[k] = type === "number" ? Number(v) : type === "bool" ? v === "true" : type === "json" ? JSON.parse(v) : type === "list" ? v.split(",").map((s) => s.trim()).filter(Boolean) : v;
  }
  return out;
}

function Step({ n, title, description, error, children }: { n: number; title: string; description?: string; error?: string; children: React.ReactNode }) {
  return (
    <Panel>
      <header className="flex items-start gap-3 border-b border-line px-4 py-3">
        <span className="flex size-5 shrink-0 items-center justify-center rounded-full bg-accent-soft text-2xs font-semibold text-accent">{n}</span>
        <div>
          <h2 className="text-sm font-semibold">{title}</h2>
          {description && <p className="mt-0.5 text-xs text-subtle">{description}</p>}
          {error && <p className="mt-0.5 text-xs text-crit">{error}</p>}
        </div>
      </header>
      <div className="p-4">{children}</div>
    </Panel>
  );
}

function PromptRow({ pick, prompts, onChange, onRemove }: { pick: PromptPick; prompts: Prompt[]; onChange: (p: PromptPick) => void; onRemove?: () => void }) {
  const versions = useQuery({
    queryKey: useProjectKey("prompt", pick.prompt_id, "versions"),
    queryFn: () => get<PromptVersion[]>(`/prompts/${pick.prompt_id}/versions`),
    enabled: !!pick.prompt_id,
  });
  return (
    <div className="grid grid-cols-[1fr_200px_auto] gap-2">
      <NativeSelect aria-label="Prompt" value={pick.prompt_id} onChange={(e) => onChange({ prompt_id: e.target.value, version_id: "" })}>
        {prompts.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </NativeSelect>
      <NativeSelect aria-label="Prompt version" value={pick.version_id} onChange={(e) => onChange({ ...pick, version_id: e.target.value })}>
        <option value="">Active version</option>
        {versions.data?.map((v) => (
          <option key={v.id} value={v.id}>
            v{v.version_number}
            {v.is_active ? " (active)" : ""}
          </option>
        ))}
      </NativeSelect>
      {onRemove ? (
        <Button type="button" size="icon" variant="ghost" aria-label="Remove prompt" onClick={onRemove}>
          <X />
        </Button>
      ) : (
        <span className="w-8" />
      )}
    </div>
  );
}

function TargetRow({ target, providers, onChange, onRemove }: { target: Target; providers: Provider[]; onChange: (t: Target) => void; onRemove?: () => void }) {
  const models = useQuery({
    queryKey: useProjectKey("providers", target.provider_connection_id, "models"),
    queryFn: () => get<ModelEntry[]>(`/providers/${target.provider_connection_id}/models`),
    enabled: !!target.provider_connection_id,
    staleTime: 5 * 60_000,
  });
  return (
    <div className="grid grid-cols-[1fr_1fr_96px_auto] gap-2">
      <NativeSelect aria-label="Provider" value={target.provider_connection_id} onChange={(e) => onChange({ ...target, provider_connection_id: e.target.value, model: "" })}>
        {providers.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </NativeSelect>
      {models.data?.length ? (
        <NativeSelect aria-label="Model" value={target.model} onChange={(e) => onChange({ ...target, model: e.target.value })}>
          <option value="">Provider default</option>
          {models.data.map((m) => (
            <option key={m.model_identifier} value={m.model_identifier}>
              {m.model_identifier}
            </option>
          ))}
        </NativeSelect>
      ) : (
        <Input aria-label="Model" value={target.model} onChange={(e) => onChange({ ...target, model: e.target.value })} placeholder="Provider default" />
      )}
      <Input aria-label="Temperature" type="number" step="0.1" min={0} max={2} value={target.temperature} onChange={(e) => onChange({ ...target, temperature: e.target.value })} placeholder="temp." />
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
