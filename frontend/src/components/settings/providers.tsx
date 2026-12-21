"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, KeyRound, MoreHorizontal, Plus, XCircle } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, LoadingRows, Mono, SimulatedBadge, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter, Menu, MenuContent, MenuItem, MenuTrigger } from "@/components/ui/overlays";
import { Badge } from "@/components/ui/primitives";
import { ApiError, del, get, patch, post } from "@/lib/api/client";
import type { CatalogEntry, ModelEntry, Provider, ProviderTest } from "@/lib/api/types";
import { ago, ms, num, usd } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, SettingsTable, Td } from "./shared";

function StatusCell({ p }: { p: Provider }) {
  if (p.status === "healthy")
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-good">
        <CheckCircle2 className="size-3.5" /> Healthy
        {p.last_latency_ms != null && <span className="text-subtle">· {ms(p.last_latency_ms)}</span>}
      </span>
    );
  if (p.status === "failing")
    return (
      <span className="inline-flex items-center gap-1.5 text-xs text-crit" title={p.last_error ?? undefined}>
        <XCircle className="size-3.5" /> Failing
      </span>
    );
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-subtle">
      <CircleDashed className="size-3.5" /> Not tested
    </span>
  );
}

export function ProviderSettings() {
  const { can } = useWorkspace();
  const qc = useQueryClient();
  const manage = can("providers:manage");
  const canTest = can("prompts:execute");
  const providers = useQuery({ queryKey: useProjectKey("providers"), queryFn: () => get<Provider[]>("/providers") });
  const catalog = useQuery({ queryKey: ["provider-catalog"], queryFn: () => get<CatalogEntry[]>("/providers/catalog", undefined, { project: false }), staleTime: Infinity });
  const [editing, setEditing] = React.useState<Provider | "new" | null>(null);
  const [modelsFor, setModelsFor] = React.useState<Provider | null>(null);
  const [testing, setTesting] = React.useState<string | null>(null);

  const refresh = () => qc.invalidateQueries({ queryKey: ["providers"] });
  const test = async (p: Provider) => {
    setTesting(p.id);
    try {
      const r = await post<ProviderTest>(`/providers/${p.id}/test`);
      if (r.ok) toast.success(`${p.name}: connected in ${ms(r.latency_ms)}${r.models_available != null ? ` · ${r.models_available} models` : ""}`);
      else toast.error(`${p.name}: ${r.message}`);
      refresh();
    } catch (e) {
      toastError(e, "Test failed");
    } finally {
      setTesting(null);
    }
  };

  return (
    <div className="space-y-4">
      <Section
        title="Model providers"
        description="Connections used by the prompt playground, evaluations and model comparison. Keys are encrypted at rest (Fernet) and never sent back to the browser; only a masked hint is shown."
        actions={
          manage && (
            <Button variant="primary" size="sm" onClick={() => setEditing("new")}>
              <Plus /> Add provider
            </Button>
          )
        }
      >
        {providers.isLoading ? (
          <LoadingRows rows={3} className="p-4" />
        ) : providers.isError ? (
          <ErrorState error={providers.error} onRetry={() => providers.refetch()} className="m-4" />
        ) : !providers.data!.length ? (
          <EmptyState
            icon={KeyRound}
            title="No providers connected"
            description="Add OpenAI, Anthropic, Gemini, Ollama or any OpenAI-compatible endpoint. The offline mock provider works without a key."
            action={manage && <Button variant="primary" onClick={() => setEditing("new")}>Add provider</Button>}
          />
        ) : (
          <SettingsTable head={["Connection", "Default model", "Credential", "Status", ""]}>
            {providers.data!.map((p) => (
              <tr key={p.id}>
                <Td>
                  <div className="flex items-center gap-2 font-medium">
                    {p.name} {p.provider === "mock" && <SimulatedBadge />}
                  </div>
                  <div className="text-xs text-subtle">
                    {p.provider_label !== p.name && p.provider_label}
                    {p.base_url && <Mono className={p.provider_label !== p.name ? "ml-1.5" : undefined}>{p.base_url}</Mono>}
                  </div>
                </Td>
                <Td>{p.default_model ? <Mono className="text-xs">{p.default_model}</Mono> : <span className="text-xs text-subtle">—</span>}</Td>
                <Td>{p.credential_hint ? <Mono className="text-xs text-muted">{p.credential_hint}</Mono> : <span className="text-xs text-subtle">{p.has_credentials ? "set" : "none"}</span>}</Td>
                <Td>
                  <StatusCell p={p} />
                  {p.last_checked_at && <div className="text-2xs text-subtle">checked {ago(p.last_checked_at)}</div>}
                  {p.status === "failing" && p.last_error && <div className="max-w-64 truncate text-2xs text-crit" title={p.last_error}>{p.last_error}</div>}
                </Td>
                <Td>
                  <div className="flex items-center justify-end gap-1">
                    {canTest && (
                      <Button size="sm" variant="secondary" loading={testing === p.id} onClick={() => test(p)}>
                        Test
                      </Button>
                    )}
                    <Menu>
                      <MenuTrigger asChild>
                        <Button size="icon-sm" variant="ghost" aria-label={`More actions for ${p.name}`}>
                          <MoreHorizontal />
                        </Button>
                      </MenuTrigger>
                      <MenuContent>
                        {canTest && <MenuItem onSelect={() => setModelsFor(p)}>Discover models</MenuItem>}
                        {manage && <MenuItem onSelect={() => setEditing(p)}>Edit / rotate key</MenuItem>}
                      </MenuContent>
                    </Menu>
                    {manage && (
                      <Confirm
                        trigger={
                          <Button size="sm" variant="danger-ghost">
                            Delete
                          </Button>
                        }
                        title={`Delete ${p.name}?`}
                        description="The encrypted credential is destroyed. Past traces and evaluation results keep their recorded provider and model names."
                        confirmLabel="Delete provider"
                        onConfirm={async () => {
                          try {
                            await del(`/providers/${p.id}`);
                            toast.success("Provider deleted");
                            refresh();
                          } catch (e) {
                            toastError(e);
                          }
                        }}
                      />
                    )}
                  </div>
                </Td>
              </tr>
            ))}
          </SettingsTable>
        )}
        {!manage && <div className="p-4"><ReadOnlyNote>Only project owners can add or edit provider connections.</ReadOnlyNote></div>}
      </Section>
      {editing && catalog.data && (
        <ProviderDialog catalog={catalog.data} provider={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={refresh} />
      )}
      {modelsFor && <ModelsDialog provider={modelsFor} onClose={() => setModelsFor(null)} />}
    </div>
  );
}

function ProviderDialog({ catalog, provider, onClose, onSaved }: { catalog: CatalogEntry[]; provider: Provider | null; onClose: () => void; onSaved: () => void }) {
  const editing = provider !== null;
  const [kind, setKind] = React.useState<string>(provider?.provider ?? catalog.find((c) => c.key === "openai")?.key ?? catalog[0].key);
  const spec = catalog.find((c) => c.key === kind)!;
  const [name, setName] = React.useState(provider?.name ?? spec.label);
  const [apiKey, setApiKey] = React.useState("");
  const [baseUrl, setBaseUrl] = React.useState(provider?.base_url ?? "");
  const [model, setModel] = React.useState(provider?.default_model ?? "");
  const [timeout, setTimeoutS] = React.useState(String(provider?.timeout_seconds ?? 60));
  const [retries, setRetries] = React.useState(String(provider?.max_retries ?? 2));
  const [errors, setErrors] = React.useState<Record<string, string>>({});

  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = {
        name: name.trim(),
        base_url: baseUrl.trim() || null,
        default_model: model.trim() || null,
        timeout_seconds: Number(timeout),
        max_retries: Number(retries),
      };
      if (apiKey) body.api_key = apiKey;
      return editing ? patch<Provider>(`/providers/${provider.id}`, body) : post<Provider>("/providers", { ...body, provider: kind });
    },
    onSuccess: (p) => {
      toast.success(editing ? (apiKey ? `${p.name}: key rotated` : `${p.name} saved`) : `${p.name} connected. Run a test to check the credentials.`);
      onSaved();
      onClose();
    },
    onError: (e) => {
      if (e instanceof ApiError && Object.keys(e.fieldErrors).length) setErrors(e.fieldErrors);
      else toastError(e);
    },
  });

  const validate = () => {
    const errs: Record<string, string> = {};
    if (!name.trim()) errs.name = "Name is required";
    if (!editing && spec.requires_api_key && !apiKey) errs.api_key = `${spec.label} needs an API key`;
    if (spec.requires_base_url && !baseUrl.trim() && !spec.default_base_url) errs.base_url = "Base URL is required";
    if (baseUrl.trim() && !/^https?:\/\//.test(baseUrl.trim())) errs.base_url = "Must start with http:// or https://";
    const t = Number(timeout);
    if (!(t > 0 && t <= 600)) errs.timeout_seconds = "Between 1 and 600 seconds";
    const r = Number(retries);
    if (!(Number.isInteger(r) && r >= 0 && r <= 10)) errs.max_retries = "0–10";
    setErrors(errs);
    return !Object.keys(errs).length;
  };

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={editing ? `Edit ${provider.name}` : "Add provider"} description={editing ? "Leave the key empty to keep the current one; enter a new one to rotate it." : "The key is encrypted before it's stored."}>
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (validate()) save.mutate();
          }}
          noValidate
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Provider">
              <NativeSelect
                value={kind}
                disabled={editing}
                onChange={(e) => {
                  const next = catalog.find((c) => c.key === e.target.value)!;
                  if (name === spec.label) setName(next.label);
                  setKind(next.key);
                }}
              >
                {catalog.map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Name" error={errors.name}>
              <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
            </Field>
          </div>
          {(spec.requires_api_key || kind === "openai_compatible") && (
            <Field
              label={editing ? "New API key" : "API key"}
              error={errors.api_key}
              hint={editing ? (provider.credential_hint ? `Current: ${provider.credential_hint}` : "No key stored") : spec.requires_api_key ? undefined : "Optional for local servers"}
            >
              <Input type="password" value={apiKey} onChange={(e) => setApiKey(e.target.value)} autoComplete="off" spellCheck={false} placeholder={editing ? "Leave empty to keep" : "sk-…"} />
            </Field>
          )}
          {(spec.requires_base_url || spec.default_base_url || kind === "openai_compatible") && (
            <Field label="Base URL" error={errors.base_url} hint={spec.default_base_url ? `Default: ${spec.default_base_url}` : undefined}>
              <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder={spec.default_base_url ?? "https://…/v1"} spellCheck={false} />
            </Field>
          )}
          <div className="grid gap-4 sm:grid-cols-[1fr_7rem_7rem]">
            <Field label="Default model" hint="Optional">
              <Input value={model} onChange={(e) => setModel(e.target.value)} spellCheck={false} placeholder={kind === "mock" ? "mock-fast" : ""} />
            </Field>
            <Field label="Timeout (s)" error={errors.timeout_seconds}>
              <Input type="number" min={1} max={600} value={timeout} onChange={(e) => setTimeoutS(e.target.value)} />
            </Field>
            <Field label="Retries" error={errors.max_retries}>
              <Input type="number" min={0} max={10} value={retries} onChange={(e) => setRetries(e.target.value)} />
            </Field>
          </div>
          {kind === "mock" && <ReadOnlyNote>The mock provider is deterministic and offline. Its outputs, latencies and costs are simulated and labelled as such everywhere.</ReadOnlyNote>}
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {editing ? "Save changes" : "Add provider"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ModelsDialog({ provider, onClose }: { provider: Provider; onClose: () => void }) {
  const models = useQuery({ queryKey: ["provider-models", provider.id], queryFn: () => get<ModelEntry[]>(`/providers/${provider.id}/models`), retry: false });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent wide title={`Models on ${provider.name}`} description="Discovered from the provider where it supports listing, merged with the built-in catalog. Prices come from the pricing table.">
        {models.isLoading ? (
          <LoadingRows rows={5} />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => models.refetch()} />
        ) : (
          <div className="-mx-5">
            <SettingsTable head={["Model", "Context", "Input / 1M", "Output / 1M", "Source"]} empty="The provider returned no models.">
              {models.data!.map((m) => (
                <tr key={m.model_identifier}>
                  <Td>
                    <Mono className="text-xs">{m.model_identifier}</Mono>
                    {m.capabilities.length > 0 && <div className="mt-0.5 flex flex-wrap gap-1">{m.capabilities.map((c) => <Badge key={c}>{c}</Badge>)}</div>}
                  </Td>
                  <Td className="text-xs text-muted">{m.context_window ? num(m.context_window) : "—"}</Td>
                  <Td className="font-mono text-xs">{m.input_price_per_million != null ? usd(m.input_price_per_million) : "—"}</Td>
                  <Td className="font-mono text-xs">{m.output_price_per_million != null ? usd(m.output_price_per_million) : "—"}</Td>
                  <Td className="text-xs text-subtle">{m.source}</Td>
                </tr>
              ))}
            </SettingsTable>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
