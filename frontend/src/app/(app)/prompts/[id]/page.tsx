"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, CheckCircle2, Play, Plus, Square, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { CodeEditor } from "@/components/code-editor";
import { CopyButton, EmptyState, ErrorState, LoadingRows, Mono, SimulatedBadge, StatusBadge, toastError } from "@/components/common";
import { useCrumb } from "@/components/shell/app-shell";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Confirm } from "@/components/ui/overlays";
import { Badge, Panel, PanelHeader, Skeleton, Switch, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { ApiError, apiFetch, del, get, post } from "@/lib/api/client";
import type { ExecuteResponse, ExecutionResult, ModelEntry, PromptDetail, PromptDiff, PromptMessage, PromptVersion, Provider } from "@/lib/api/types";
import { ago, compact, dateTime, ms, usd } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

const VAR_RE = /\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}/g;
const extractVars = (messages: { content: string }[]) => [...new Set(messages.flatMap((m) => [...m.content.matchAll(VAR_RE)].map((x) => x[1])))];
const TABS = ["editor", "playground", "history", "compare"] as const;

type Config = {
  provider_connection_id?: string | null;
  model?: string | null;
  temperature?: number | null;
  max_tokens?: number | null;
  top_p?: number | null;
  response_format?: "text" | "json";
};

export default function PromptPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <PromptDetailView />
    </React.Suspense>
  );
}

function PromptDetailView() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const { can } = useWorkspace();
  const prompt = useQuery({ queryKey: useProjectKey("prompt", id), queryFn: () => get<PromptDetail>(`/prompts/${id}`) });
  const versions = useQuery({ queryKey: useProjectKey("prompt", id, "versions"), queryFn: () => get<PromptVersion[]>(`/prompts/${id}/versions`) });
  useCrumb(prompt.data?.name ?? null);

  const tab = (TABS as readonly string[]).includes(params.get("tab") ?? "") ? params.get("tab")! : "editor";
  const vParam = params.get("v");
  const setParams = (next: Record<string, string | null>) => {
    const sp = new URLSearchParams(params.toString());
    Object.entries(next).forEach(([k, v]) => (v == null ? sp.delete(k) : sp.set(k, v)));
    router.replace(`${pathname}?${sp}`, { scroll: false });
  };

  const list = versions.data ?? [];
  const selected = list.find((v) => String(v.version_number) === vParam) ?? list.find((v) => v.is_active) ?? list[0];

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["prompt"] });
    qc.invalidateQueries({ queryKey: ["prompts"] });
  };

  if (prompt.isLoading || versions.isLoading) return <Skeleton className="h-[70vh]" />;
  if (prompt.isError || !prompt.data)
    return (
      <Panel>
        <ErrorState error={prompt.error} onRetry={() => prompt.refetch()} />
      </Panel>
    );
  const p = prompt.data;

  return (
    <>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link href="/prompts" className="mb-2 inline-flex items-center gap-1 text-xs text-subtle hover:text-fg">
            <ArrowLeft className="size-3" /> Prompts
          </Link>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight">{p.name}</h1>
            {p.active_version_number && <Badge tone="accent">v{p.active_version_number} active</Badge>}
            {p.tags.map((t) => (
              <Badge key={t}>{t}</Badge>
            ))}
          </div>
          {p.description && <p className="mt-1 max-w-2xl text-sm text-muted">{p.description}</p>}
          <p className="mt-1 flex items-center gap-1 text-xs text-subtle">
            SDK: <Mono>client.get_prompt(&quot;{p.name}&quot;)</Mono>
            <CopyButton value={`client.get_prompt("${p.name}")`} label="Copy SDK call" />
          </p>
        </div>
        <div className="flex items-center gap-2">
          <NativeSelect aria-label="Version" value={selected?.version_number ?? ""} onChange={(e) => setParams({ v: e.target.value })} className="w-64">
            {list.map((v) => (
              <option key={v.id} value={v.version_number}>
                v{v.version_number}
                {v.is_active ? " (active)" : ""} · {v.commit_message ? v.commit_message.slice(0, 32) : ago(v.created_at)}
              </option>
            ))}
          </NativeSelect>
          {can("prompts:write") && (
            <Confirm
              trigger={
                <Button variant="danger-ghost" size="icon" aria-label="Delete prompt">
                  <Trash2 />
                </Button>
              }
              title={`Delete “${p.name}”?`}
              description="All versions are deleted. Evaluation runs keep their own copy of the prompt they used. Applications fetching this prompt by name will get a 404."
              confirmLabel="Delete prompt"
              onConfirm={async () => {
                try {
                  await del(`/prompts/${p.id}`);
                  toast.success("Prompt deleted");
                  qc.invalidateQueries({ queryKey: ["prompts"] });
                  router.push("/prompts");
                } catch (e) {
                  toastError(e);
                }
              }}
            />
          )}
        </div>
      </div>

      <Tabs value={tab} onValueChange={(t) => setParams({ tab: t })}>
        <TabsList>
          <TabsTrigger value="editor">Editor</TabsTrigger>
          <TabsTrigger value="playground">Playground</TabsTrigger>
          <TabsTrigger value="history">History ({list.length})</TabsTrigger>
          <TabsTrigger value="compare">Compare versions</TabsTrigger>
        </TabsList>
        <TabsContent value="editor">
          {selected && tab === "editor" && (
            <EditorTab
              key={selected.id}
              prompt={p}
              version={selected}
              onSaved={(v) => {
                invalidate();
                setParams({ v: String(v.version_number) });
              }}
            />
          )}
        </TabsContent>
        <TabsContent value="playground">{selected && tab === "playground" && <Playground key={selected.id} prompt={p} version={selected} />}</TabsContent>
        <TabsContent value="history">
          {tab === "history" && (
            <History
              prompt={p}
              versions={list}
              onOpen={(v) => setParams({ v: String(v), tab: "editor" })}
              onDiff={(a, b) => setParams({ tab: "compare", from: String(a), to: String(b) })}
              onChanged={invalidate}
            />
          )}
        </TabsContent>
        <TabsContent value="compare">{tab === "compare" && <Compare prompt={p} versions={list} from={params.get("from")} to={params.get("to")} onChange={(f, t) => setParams({ from: f, to: t })} />}</TabsContent>
      </Tabs>
    </>
  );
}

// ── Editor ──────────────────────────────────────────────────────────────────
function useProviders() {
  return useQuery({ queryKey: useProjectKey("providers"), queryFn: () => get<Provider[]>("/providers") });
}
function useModels(providerId: string | null | undefined) {
  return useQuery({
    queryKey: useProjectKey("providers", providerId, "models"),
    queryFn: () => get<ModelEntry[]>(`/providers/${providerId}/models`),
    enabled: !!providerId,
    staleTime: 5 * 60_000,
  });
}

function EditorTab({ prompt, version, onSaved }: { prompt: PromptDetail; version: PromptVersion; onSaved: (v: PromptVersion) => void }) {
  const { can } = useWorkspace();
  const editable = can("prompts:write");
  const [messages, setMessages] = React.useState<PromptMessage[]>(version.messages);
  const [config, setConfig] = React.useState<Config>(version.model_configuration as Config);
  const [commit, setCommit] = React.useState("");
  const [activate, setActivate] = React.useState(true);
  const providers = useProviders();
  const models = useModels(config.provider_connection_id);

  const dirty = JSON.stringify(messages) !== JSON.stringify(version.messages) || JSON.stringify(clean(config)) !== JSON.stringify(clean(version.model_configuration as Config));
  const vars = extractVars(messages);

  React.useEffect(() => {
    if (!dirty) return;
    const h = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [dirty]);

  const save = useMutation({
    mutationFn: () => post<PromptVersion>(`/prompts/${prompt.id}/versions`, { messages, model_configuration: clean(config), commit_message: commit, activate }),
    onSuccess: (v) => {
      toast.success(`Saved v${v.version_number}${v.is_active ? " and activated it" : ""}`);
      setCommit("");
      onSaved(v);
    },
    onError: (e) => toastError(e),
  });

  const update = (i: number, patch: Partial<PromptMessage>) => setMessages((ms) => ms.map((m, j) => (j === i ? { ...m, ...patch } : m)));

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
      <div className="space-y-3">
        {messages.map((m, i) => (
          <Panel key={i} className="p-3">
            <div className="mb-2 flex items-center gap-2">
              <NativeSelect value={m.role} disabled={!editable} onChange={(e) => update(i, { role: e.target.value as PromptMessage["role"] })} className="h-7 w-32 text-xs" aria-label={`Role of message ${i + 1}`}>
                <option value="system">system</option>
                <option value="user">user</option>
                <option value="assistant">assistant</option>
              </NativeSelect>
              <span className="text-xs text-subtle">Message {i + 1}</span>
              {editable && messages.length > 1 && (
                <Button size="icon-sm" variant="ghost" className="ml-auto" aria-label={`Remove message ${i + 1}`} onClick={() => setMessages((ms) => ms.filter((_, j) => j !== i))}>
                  <X />
                </Button>
              )}
            </div>
            <CodeEditor value={m.content} onChange={(v) => update(i, { content: v })} readOnly={!editable} ariaLabel={`${m.role} message ${i + 1}`} height={Math.min(360, Math.max(96, (m.content.split("\n").length + 1) * 20 + 16))} />
          </Panel>
        ))}
        {editable && (
          <Button variant="secondary" onClick={() => setMessages((ms) => [...ms, { role: ms.at(-1)?.role === "user" ? "assistant" : "user", content: "" }])} disabled={messages.length >= 50}>
            <Plus /> Add message
          </Button>
        )}
      </div>

      <div className="space-y-4">
        <Panel>
          <PanelHeader title="Model" description="Saved with the version and used by default in the playground and evaluations." />
          <div className="grid gap-3 p-4">
            <Field label="Provider">
              <NativeSelect
                value={config.provider_connection_id ?? ""}
                disabled={!editable}
                onChange={(e) => setConfig((c) => ({ ...c, provider_connection_id: e.target.value || null, model: null }))}
              >
                <option value="">Not set</option>
                {providers.data?.map((pr) => (
                  <option key={pr.id} value={pr.id}>
                    {pr.name}
                    {pr.provider_label && pr.provider_label !== pr.name ? ` (${pr.provider_label})` : ""}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Model" hint={models.isError ? "Couldn't list models; type a name instead" : undefined}>
              {models.data?.length ? (
                <NativeSelect value={config.model ?? ""} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, model: e.target.value || null }))}>
                  <option value="">Provider default</option>
                  {models.data.map((m) => (
                    <option key={m.model_identifier} value={m.model_identifier}>
                      {m.display_name || m.model_identifier}
                    </option>
                  ))}
                  {config.model && !models.data.some((m) => m.model_identifier === config.model) && <option value={config.model}>{config.model}</option>}
                </NativeSelect>
              ) : (
                <Input value={config.model ?? ""} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, model: e.target.value || null }))} placeholder="Provider default" />
              )}
            </Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Temperature">
                <Input type="number" step="0.1" min={0} max={2} value={config.temperature ?? ""} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, temperature: e.target.value === "" ? null : Number(e.target.value) }))} placeholder="default" />
              </Field>
              <Field label="Top p">
                <Input type="number" step="0.05" min={0} max={1} value={config.top_p ?? ""} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, top_p: e.target.value === "" ? null : Number(e.target.value) }))} placeholder="default" />
              </Field>
              <Field label="Max tokens">
                <Input type="number" min={1} value={config.max_tokens ?? ""} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, max_tokens: e.target.value === "" ? null : Number(e.target.value) }))} placeholder="default" />
              </Field>
              <Field label="Response">
                <NativeSelect value={config.response_format ?? "text"} disabled={!editable} onChange={(e) => setConfig((c) => ({ ...c, response_format: e.target.value as "text" | "json" }))}>
                  <option value="text">Text</option>
                  <option value="json">JSON</option>
                </NativeSelect>
              </Field>
            </div>
          </div>
        </Panel>
        <Panel>
          <PanelHeader title="Variables" description="Detected from {{placeholders}} in the messages" />
          <div className="flex flex-wrap gap-1.5 p-4">
            {vars.length ? vars.map((v) => <Mono key={v} className="rounded bg-sunken px-1.5 py-0.5 text-xs">{v}</Mono>) : <span className="text-sm text-subtle">No variables</span>}
          </div>
        </Panel>
        {editable && (
          <Panel className="p-4">
            <Field label="Commit message">
              <Input value={commit} onChange={(e) => setCommit(e.target.value)} placeholder="What changed and why" maxLength={500} />
            </Field>
            <label className="mt-3 flex items-center gap-2 text-sm">
              <Switch checked={activate} onCheckedChange={setActivate} /> Activate this version
            </label>
            <Button variant="primary" className="mt-4 w-full" disabled={!dirty || messages.some((m) => !m.content.trim())} loading={save.isPending} onClick={() => save.mutate()}>
              Save as v{prompt.latest_version_number + 1}
            </Button>
            <p className="mt-2 text-center text-xs text-subtle">{dirty ? "Unsaved changes" : `Editing a copy of v${version.version_number}; versions are immutable`}</p>
          </Panel>
        )}
      </div>
    </div>
  );
}

function clean(c: Config): Config {
  return Object.fromEntries(Object.entries(c ?? {}).filter(([, v]) => v !== null && v !== undefined && v !== "")) as Config;
}

// ── Playground ──────────────────────────────────────────────────────────────
type Target = { provider_connection_id: string; model: string };
type StreamState = { text: string; done?: Record<string, unknown>; error?: { message?: string; type?: string } };

function Playground({ prompt, version }: { prompt: PromptDetail; version: PromptVersion }) {
  const { can, environment } = useWorkspace();
  const providers = useProviders();
  const cfg = version.model_configuration as Config;
  const [values, setValues] = React.useState<Record<string, string>>(() => Object.fromEntries(version.variables.map((v) => [v, ""])));
  const [targetsChoice, setTargets] = React.useState<Target[] | null>(null);
  const [record, setRecord] = React.useState(true);
  const [stream, setStream] = React.useState(true);
  const [result, setResult] = React.useState<ExecuteResponse | null>(null);
  const [live, setLive] = React.useState<StreamState | null>(null);
  const [running, setRunning] = React.useState(false);
  const [missing, setMissing] = React.useState<string[]>([]);
  const abort = React.useRef<AbortController | null>(null);

  // Default target: the version's configured provider/model, else the first provider.
  const defaultProvider = providers.data?.find((pr) => pr.id === cfg.provider_connection_id) ?? providers.data?.[0];
  const targets: Target[] = targetsChoice ?? (defaultProvider ? [{ provider_connection_id: defaultProvider.id, model: cfg.model ?? defaultProvider.default_model ?? "" }] : []);

  const body = () => ({
    version_id: version.id,
    variables: values,
    targets: targets.map((t) => ({ provider_connection_id: t.provider_connection_id, model: t.model || null })),
    environment: environment ?? "development",
    record_trace: record,
  });

  const run = async () => {
    setMissing([]);
    setResult(null);
    setLive(null);
    setRunning(true);
    abort.current = new AbortController();
    try {
      if (stream && targets.length === 1) {
        setLive({ text: "" });
        const res = await apiFetch("POST", `/prompts/${prompt.id}/execute/stream`, { body: body(), signal: abort.current.signal, headers: { Accept: "text/event-stream" } });
        const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += value;
          let idx;
          while ((idx = buf.indexOf("\n\n")) >= 0) {
            const raw = buf.slice(0, idx);
            buf = buf.slice(idx + 2);
            const event = /^event: (.*)$/m.exec(raw)?.[1];
            const data = /^data: (.*)$/m.exec(raw)?.[1];
            if (!data) continue;
            const parsed = JSON.parse(data);
            if (event === "delta") setLive((s) => ({ ...(s ?? { text: "" }), text: (s?.text ?? "") + parsed.text }));
            else if (event === "done") setLive((s) => ({ ...(s ?? { text: "" }), done: parsed }));
            else if (event === "error") setLive((s) => ({ ...(s ?? { text: "" }), error: parsed }));
          }
        }
      } else {
        setResult(await post<ExecuteResponse>(`/prompts/${prompt.id}/execute`, body()));
      }
    } catch (e) {
      if ((e as Error).name === "AbortError") {
        toast("Stopped");
      } else if (e instanceof ApiError && e.code === "missing_variables") {
        setMissing(((e.details as { missing?: string[] })?.missing ?? []) as string[]);
        toast.error(e.message);
      } else toastError(e);
    } finally {
      setRunning(false);
      abort.current = null;
    }
  };

  if (!can("prompts:execute"))
    return (
      <Panel>
        <EmptyState title="You can view this prompt but not run it" description="Ask a project admin for the developer role to use the playground." />
      </Panel>
    );
  if (providers.data && !providers.data.length)
    return (
      <Panel>
        <EmptyState
          title="No model providers configured"
          description="Connect OpenAI, Anthropic, Gemini, Ollama or the built-in mock provider to run prompts."
          action={
            <Button variant="primary" asChild>
              <Link href="/settings?tab=providers">Add a provider</Link>
            </Button>
          }
        />
      </Panel>
    );

  return (
    <div className="grid gap-4 xl:grid-cols-[380px_minmax(0,1fr)]">
      <div className="space-y-4">
        <Panel>
          <PanelHeader title="Variables" description={`Values for v${version.version_number}`} />
          <div className="grid gap-3 p-4">
            {version.variables.length ? (
              version.variables.map((v) => (
                <Field key={v} label={<Mono>{v}</Mono>} error={missing.includes(v) ? "Required" : undefined}>
                  <Textarea value={values[v] ?? ""} onChange={(e) => setValues((s) => ({ ...s, [v]: e.target.value }))} rows={2} className="text-sm" />
                </Field>
              ))
            ) : (
              <p className="text-sm text-subtle">This version has no variables.</p>
            )}
          </div>
        </Panel>
        <Panel>
          <PanelHeader title="Models" description="Run up to 6 models side by side" />
          <div className="grid gap-2 p-4">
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
              <Button variant="ghost" size="sm" className="justify-self-start" onClick={() => setTargets([...targets, { provider_connection_id: providers.data![0].id, model: providers.data![0].default_model ?? "" }])}>
                <Plus /> Add model
              </Button>
            ) : null}
            <label className="mt-2 flex items-center gap-2 text-sm">
              <Switch checked={stream && targets.length === 1} disabled={targets.length !== 1} onCheckedChange={setStream} /> Stream the response
              {targets.length !== 1 && <span className="text-xs text-subtle">(single model only)</span>}
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={record} onCheckedChange={setRecord} /> Record runs as traces
            </label>
            {running && abort.current ? (
              <Button variant="secondary" className="mt-2" onClick={() => abort.current?.abort()}>
                <Square /> Stop
              </Button>
            ) : (
              <Button variant="primary" className="mt-2" onClick={run} disabled={!targets.length}>
                <Play /> Run
              </Button>
            )}
          </div>
        </Panel>
      </div>

      <div className="min-w-0 space-y-4">
        {live && <StreamCard state={live} running={running} target={targets[0]} providers={providers.data ?? []} />}
        {result && (
          <>
            <div className={cn("grid gap-4", result.results.length > 1 && "lg:grid-cols-2")}>
              {result.results.map((r, i) => (
                <ResultCard key={i} r={r} />
              ))}
            </div>
            <Panel>
              <PanelHeader title="Rendered messages" description={`v${result.version_number} with your variables filled in`} />
              <div className="space-y-2 p-4">
                {result.rendered_messages.map((m, i) => (
                  <div key={i} className="rounded-md border border-line bg-sunken p-3">
                    <p className="mb-1 text-2xs text-subtle">{m.role}</p>
                    <p className="font-mono text-xs whitespace-pre-wrap">{m.content}</p>
                  </div>
                ))}
              </div>
            </Panel>
          </>
        )}
        {!live && !result && (
          <Panel>
            <EmptyState icon={Play} title="Run the prompt to see output" description="Fill in the variables, pick one or more models, then run. Each run is recorded as a trace you can inspect." />
          </Panel>
        )}
      </div>
    </div>
  );
}

function TargetRow({ target, providers, onChange, onRemove }: { target: Target; providers: Provider[]; onChange: (t: Target) => void; onRemove?: () => void }) {
  const models = useModels(target.provider_connection_id);
  return (
    <div className="grid grid-cols-[1fr_1fr_auto] gap-2">
      <NativeSelect aria-label="Provider" value={target.provider_connection_id} onChange={(e) => onChange({ provider_connection_id: e.target.value, model: providers.find((p) => p.id === e.target.value)?.default_model ?? "" })}>
        {providers.map((p) => (
          <option key={p.id} value={p.id}>
            {p.name}
          </option>
        ))}
      </NativeSelect>
      {models.data?.length ? (
        <NativeSelect aria-label="Model" value={target.model} onChange={(e) => onChange({ ...target, model: e.target.value })}>
          {models.data.map((m) => (
            <option key={m.model_identifier} value={m.model_identifier}>
              {m.model_identifier}
            </option>
          ))}
          {target.model && !models.data.some((m) => m.model_identifier === target.model) && <option value={target.model}>{target.model}</option>}
        </NativeSelect>
      ) : (
        <Input aria-label="Model" value={target.model} onChange={(e) => onChange({ ...target, model: e.target.value })} placeholder="default" />
      )}
      {onRemove ? (
        <Button size="icon" variant="ghost" aria-label="Remove model" onClick={onRemove}>
          <X />
        </Button>
      ) : (
        <span className="w-8" />
      )}
    </div>
  );
}

function Metrics({ items }: { items: [string, React.ReactNode][] }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-line px-4 py-2 text-xs text-subtle">
      {items.map(([k, v]) => (
        <span key={k}>
          {k} <span className="font-mono text-fg tabular-nums">{v}</span>
        </span>
      ))}
    </div>
  );
}

function ResultCard({ r }: { r: ExecutionResult }) {
  return (
    <Panel className="flex min-w-0 flex-col">
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <span className="truncate font-medium">{r.model}</span>
        <span className="text-xs text-subtle">{r.provider}</span>
        {r.simulated && <SimulatedBadge />}
        <span className="ml-auto">{r.error ? <StatusBadge status="error" /> : <StatusBadge status="ok" />}</span>
      </div>
      <div className="min-h-24 flex-1 p-4">
        {r.error ? (
          <p className="text-sm text-crit">
            {String((r.error as { type?: string }).type ?? "Error")}: {String((r.error as { message?: string }).message ?? "")}
          </p>
        ) : (
          <p className="text-sm leading-relaxed whitespace-pre-wrap">{r.output}</p>
        )}
      </div>
      <Metrics
        items={[
          ["Latency", ms(r.latency_ms)],
          ["First token", ms(r.time_to_first_token_ms)],
          ["Tokens", `${compact(r.input_tokens)} → ${compact(r.output_tokens)}`],
          ["Est. cost", usd(r.estimated_cost)],
        ]}
      />
      {r.trace_id && (
        <Link href={`/traces/${r.trace_id}`} className="border-t border-line px-4 py-2 text-xs text-accent hover:underline">
          Open trace
        </Link>
      )}
    </Panel>
  );
}

function StreamCard({ state, running, target, providers }: { state: StreamState; running: boolean; target?: Target; providers: Provider[] }) {
  const d = state.done as { latency_ms?: number; time_to_first_token_ms?: number; input_tokens?: number; output_tokens?: number; model?: string; simulated?: boolean } | undefined;
  return (
    <Panel>
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <span className="font-medium">{d?.model ?? target?.model ?? "model"}</span>
        <span className="text-xs text-subtle">{providers.find((p) => p.id === target?.provider_connection_id)?.name}</span>
        {d?.simulated && <SimulatedBadge />}
        <span className="ml-auto">{state.error ? <StatusBadge status="error" /> : running ? <StatusBadge status="running" /> : <StatusBadge status="ok" />}</span>
      </div>
      <div className="min-h-24 p-4" aria-live="polite">
        <p className="text-sm leading-relaxed whitespace-pre-wrap">
          {state.text}
          {running && <span className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-accent align-text-bottom" aria-hidden />}
        </p>
        {state.error && <p className="mt-2 text-sm text-crit">{state.error.message ?? "The provider returned an error"}</p>}
      </div>
      {d && (
        <Metrics
          items={[
            ["Latency", ms(d.latency_ms)],
            ["First token", ms(d.time_to_first_token_ms)],
            ["Tokens", `${compact(d.input_tokens)} → ${compact(d.output_tokens)}`],
          ]}
        />
      )}
      {d && <p className="border-t border-line px-4 py-2 text-xs text-subtle">Streamed runs aren&apos;t recorded as traces; turn streaming off to record and price the run.</p>}
    </Panel>
  );
}

// ── History ─────────────────────────────────────────────────────────────────
function History({ prompt, versions, onOpen, onDiff, onChanged }: { prompt: PromptDetail; versions: PromptVersion[]; onOpen: (v: number) => void; onDiff: (a: number, b: number) => void; onChanged: () => void }) {
  const { can } = useWorkspace();
  const activate = useMutation({
    mutationFn: (v: PromptVersion) => post<PromptDetail>(`/prompts/${prompt.id}/activate`, { version_id: v.id }),
    onSuccess: (_, v) => {
      toast.success(`v${v.version_number} is now active`);
      onChanged();
    },
    onError: (e) => toastError(e),
  });
  if (!versions.length) return <LoadingRows rows={3} />;
  return (
    <Panel>
      <ol>
        {versions.map((v, i) => {
          const prev = versions[i + 1];
          return (
            <li key={v.id} className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3 last:border-0">
              <Badge tone={v.is_active ? "accent" : "neutral"}>v{v.version_number}</Badge>
              <div className="min-w-0 flex-1">
                <p className="text-sm">{v.commit_message || <span className="text-subtle">No commit message</span>}</p>
                <p className="text-xs text-subtle">
                  {v.created_by_email ?? "unknown"} · {dateTime(v.created_at)} · {(v.model_configuration as Config).model ?? "default model"} · {v.variables.length} variable{v.variables.length === 1 ? "" : "s"}
                </p>
              </div>
              {v.is_active && (
                <span className="flex items-center gap-1 text-xs text-good">
                  <CheckCircle2 className="size-3.5" /> Active
                </span>
              )}
              <div className="flex gap-1">
                <Button size="sm" variant="ghost" onClick={() => onOpen(v.version_number)}>
                  Open
                </Button>
                {prev && (
                  <Button size="sm" variant="ghost" onClick={() => onDiff(prev.version_number, v.version_number)}>
                    Diff with v{prev.version_number}
                  </Button>
                )}
                {!v.is_active && can("prompts:write") && (
                  <Button size="sm" variant="secondary" loading={activate.isPending && activate.variables?.id === v.id} onClick={() => activate.mutate(v)}>
                    {versions.find((x) => x.is_active) && versions.find((x) => x.is_active)!.version_number > v.version_number ? "Roll back to this" : "Activate"}
                  </Button>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

// ── Compare ─────────────────────────────────────────────────────────────────
function Compare({ prompt, versions, from, to, onChange }: { prompt: PromptDetail; versions: PromptVersion[]; from: string | null; to: string | null; onChange: (f: string, t: string) => void }) {
  const a = from ?? String(versions[1]?.version_number ?? versions[0]?.version_number ?? 1);
  const b = to ?? String(versions[0]?.version_number ?? 1);
  const diff = useQuery({
    queryKey: useProjectKey("prompt", prompt.id, "diff", a, b),
    queryFn: () => get<PromptDiff>(`/prompts/${prompt.id}/diff`, { from_version: a, to_version: b }),
    enabled: versions.length > 0,
  });
  if (versions.length < 2)
    return (
      <Panel>
        <EmptyState title="Only one version so far" description="Save a change in the editor to create a second version, then compare them here." />
      </Panel>
    );
  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3 text-sm">
        Compare
        <NativeSelect aria-label="From version" value={a} onChange={(e) => onChange(e.target.value, b)} className="w-24">
          {versions.map((v) => (
            <option key={v.id} value={v.version_number}>
              v{v.version_number}
            </option>
          ))}
        </NativeSelect>
        with
        <NativeSelect aria-label="To version" value={b} onChange={(e) => onChange(a, e.target.value)} className="w-24">
          {versions.map((v) => (
            <option key={v.id} value={v.version_number}>
              v{v.version_number}
            </option>
          ))}
        </NativeSelect>
        {diff.data && (
          <span className="ml-auto font-mono text-xs">
            <span className="text-good">+{diff.data.stats.added}</span> <span className="text-crit">−{diff.data.stats.removed}</span>
          </span>
        )}
      </div>
      {diff.isLoading ? (
        <LoadingRows rows={6} />
      ) : diff.isError ? (
        <ErrorState error={diff.error} onRetry={() => diff.refetch()} />
      ) : diff.data ? (
        <>
          {diff.data.config_changes.length > 0 && (
            <div className="border-b border-line px-4 py-3">
              <p className="mb-2 text-xs font-medium text-muted">Model settings</p>
              <ul className="space-y-1 font-mono text-xs">
                {diff.data.config_changes.map((c) => (
                  <li key={String(c.key)}>
                    {String(c.key)}: <span className="text-crit line-through">{JSON.stringify(c.from) ?? "unset"}</span> → <span className="text-good">{JSON.stringify(c.to) ?? "unset"}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div className="overflow-x-auto py-2 font-mono text-xs leading-5" role="table" aria-label={`Changes from v${a} to v${b}`}>
            {diff.data.lines.map((l, i) => {
              const op = l.op as string;
              const text = (op === "added" ? l.right : l.left) as string;
              const heading = text?.startsWith("### ");
              return (
                <div
                  key={i}
                  role="row"
                  className={cn("flex px-4 whitespace-pre-wrap", op === "added" && "bg-good-soft", op === "removed" && "bg-crit-soft", heading && op === "equal" && "mt-2 text-subtle")}
                >
                  <span className={cn("w-5 shrink-0 select-none", op === "added" ? "text-good" : op === "removed" ? "text-crit" : "text-subtle")} aria-label={op}>
                    {op === "added" ? "+" : op === "removed" ? "−" : " "}
                  </span>
                  <span className="min-w-0">{heading ? text.replace("### ", "— ") : text || " "}</span>
                </div>
              );
            })}
            {diff.data.lines.every((l) => l.op === "equal") && !diff.data.config_changes.length && <p className="px-4 py-6 text-center font-sans text-sm text-subtle">These versions are identical.</p>}
          </div>
        </>
      ) : null}
    </Panel>
  );
}
