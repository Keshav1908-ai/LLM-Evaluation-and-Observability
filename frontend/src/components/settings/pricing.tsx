"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, Plus } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, Mono, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge } from "@/components/ui/primitives";
import { ApiError, get, post } from "@/lib/api/client";
import type { ModelEntry, Pricing } from "@/lib/api/types";
import { date, dateTime } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, SettingsTable, Td } from "./shared";

const price = (v: number | null | undefined) => (v == null ? "—" : `$${v.toLocaleString(undefined, { maximumFractionDigits: 4 })}`);

export function PricingSettings() {
  const { can } = useWorkspace();
  const manage = can("pricing:manage");
  const models = useQuery({ queryKey: useProjectKey("models"), queryFn: () => get<ModelEntry[]>("/models") });
  const [q, setQ] = React.useState("");
  const [historyFor, setHistoryFor] = React.useState<ModelEntry | null>(null);
  const [editing, setEditing] = React.useState<Partial<ModelEntry> | null>(null);
  const rows = (models.data ?? []).filter((m) => !q || `${m.provider} ${m.model_identifier}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="space-y-4">
      <Section
        title="Model pricing"
        description="Used to compute cost for every LLM span and evaluation result. Prices are versioned: a new price applies from its effective date and never rewrites past costs. Project prices override the global defaults."
        actions={
          <>
            <Input aria-label="Filter models" placeholder="Filter models" value={q} onChange={(e) => setQ(e.target.value)} className="h-7 w-44 text-xs" />
            {manage && (
              <Button size="sm" variant="primary" onClick={() => setEditing({})}>
                <Plus /> Add price
              </Button>
            )}
          </>
        }
      >
        {models.isLoading ? (
          <LoadingRows rows={6} className="p-4" />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => models.refetch()} className="m-4" />
        ) : (
          <SettingsTable head={["Model", "Input / 1M tokens", "Output / 1M tokens", "Effective", "Scope", ""]} empty="No models match.">
            {rows.map((m) => (
              <tr key={`${m.provider}/${m.model_identifier}`}>
                <Td>
                  <Mono className="text-xs">{m.model_identifier}</Mono>
                  <div className="text-2xs text-subtle">{m.provider}</div>
                </Td>
                <Td className="font-mono text-xs tabular-nums">{price(m.input_price_per_million)}</Td>
                <Td className="font-mono text-xs tabular-nums">{price(m.output_price_per_million)}</Td>
                <Td className="text-xs text-muted">
                  {m.pricing_effective_at ? date(m.pricing_effective_at) : <span className="text-subtle">no price — cost not tracked</span>}
                  {m.pricing_version != null && <span className="ml-1 text-subtle">v{m.pricing_version}</span>}
                </Td>
                <Td>{m.pricing_scope && <Badge tone={m.pricing_scope === "project" ? "accent" : "neutral"}>{m.pricing_scope}</Badge>}</Td>
                <Td>
                  <div className="flex justify-end gap-1">
                    {m.pricing_version != null && (
                      <Button size="sm" variant="ghost" onClick={() => setHistoryFor(m)}>
                        <History /> History
                      </Button>
                    )}
                    {manage && (
                      <Button size="sm" variant="secondary" onClick={() => setEditing(m)}>
                        Update
                      </Button>
                    )}
                  </div>
                </Td>
              </tr>
            ))}
          </SettingsTable>
        )}
        {!manage && (
          <div className="p-4">
            <ReadOnlyNote>Only project owners can change prices.</ReadOnlyNote>
          </div>
        )}
      </Section>
      {historyFor && <HistoryDialog model={historyFor} onClose={() => setHistoryFor(null)} />}
      {editing && <PriceDialog model={editing} onClose={() => setEditing(null)} />}
    </div>
  );
}

function HistoryDialog({ model, onClose }: { model: ModelEntry; onClose: () => void }) {
  const hist = useQuery({ queryKey: useProjectKey("pricing-history", model.model_identifier), queryFn: () => get<Pricing[]>("/models/pricing", { model: model.model_identifier }) });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent wide title={`Price history: ${model.model_identifier}`}>
        {hist.isLoading ? (
          <LoadingRows rows={3} />
        ) : hist.isError ? (
          <ErrorState error={hist.error} />
        ) : (
          <div className="-mx-5">
            <SettingsTable head={["Version", "Input / 1M", "Output / 1M", "Effective from", "Scope", "Source"]}>
              {hist.data!.map((p) => (
                <tr key={p.id}>
                  <Td className="font-mono text-xs">v{p.version}</Td>
                  <Td className="font-mono text-xs">{price(p.input_price_per_million)}</Td>
                  <Td className="font-mono text-xs">{price(p.output_price_per_million)}</Td>
                  <Td className="text-xs">{dateTime(p.effective_at)}</Td>
                  <Td>
                    <Badge tone={p.scope === "project" ? "accent" : "neutral"}>{p.scope}</Badge>
                  </Td>
                  <Td className="max-w-48 truncate text-xs text-subtle" title={p.source}>
                    {p.source}
                  </Td>
                </tr>
              ))}
            </SettingsTable>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function PriceDialog({ model, onClose }: { model: Partial<ModelEntry>; onClose: () => void }) {
  const qc = useQueryClient();
  const existing = Boolean(model.model_identifier);
  const [provider, setProvider] = React.useState(model.provider ?? "");
  const [identifier, setIdentifier] = React.useState(model.model_identifier ?? "");
  const [input, setInput] = React.useState(model.input_price_per_million != null ? String(model.input_price_per_million) : "");
  const [output, setOutput] = React.useState(model.output_price_per_million != null ? String(model.output_price_per_million) : "");
  const [effective, setEffective] = React.useState("");
  const [source, setSource] = React.useState("");
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const save = useMutation({
    mutationFn: () =>
      post<Pricing>("/models/pricing", {
        provider: provider.trim(),
        model_identifier: identifier.trim(),
        input_price_per_million: Number(input),
        output_price_per_million: Number(output),
        effective_at: effective ? new Date(effective).toISOString() : null,
        source: source.trim() || "manual",
      }),
    onSuccess: (p) => {
      toast.success(`${p.model_identifier}: price v${p.version} saved`);
      qc.invalidateQueries({ queryKey: ["models"] });
      qc.invalidateQueries({ queryKey: ["pricing-history"] });
      onClose();
    },
    onError: (e) => (e instanceof ApiError && Object.keys(e.fieldErrors).length ? setErrors(e.fieldErrors) : toastError(e)),
  });
  const validate = () => {
    const errs: Record<string, string> = {};
    if (!provider.trim()) errs.provider = "Required";
    if (!identifier.trim()) errs.model_identifier = "Required";
    for (const [k, v] of [["input_price_per_million", input], ["output_price_per_million", output]] as const) {
      const n = Number(v);
      if (v === "" || !Number.isFinite(n) || n < 0 || n > 100000) errs[k] = "0 – 100,000";
    }
    setErrors(errs);
    return !Object.keys(errs).length;
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={existing ? `New price for ${model.model_identifier}` : "Add model price"} description="Adds a new version. Costs already recorded keep the price that applied at the time.">
        <form
          className="grid gap-4"
          noValidate
          onSubmit={(e) => {
            e.preventDefault();
            if (validate()) save.mutate();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Provider" error={errors.provider} hint={existing ? undefined : "e.g. openai, anthropic, gemini"}>
              <Input value={provider} onChange={(e) => setProvider(e.target.value)} disabled={existing} />
            </Field>
            <Field label="Model" error={errors.model_identifier}>
              <Input value={identifier} onChange={(e) => setIdentifier(e.target.value)} disabled={existing} className="font-mono" />
            </Field>
            <Field label="Input, USD per 1M tokens" error={errors.input_price_per_million}>
              <Input type="number" step="any" min={0} value={input} onChange={(e) => setInput(e.target.value)} />
            </Field>
            <Field label="Output, USD per 1M tokens" error={errors.output_price_per_million}>
              <Input type="number" step="any" min={0} value={output} onChange={(e) => setOutput(e.target.value)} />
            </Field>
            <Field label="Effective from" hint="Empty means now">
              <Input type="datetime-local" value={effective} onChange={(e) => setEffective(e.target.value)} />
            </Field>
            <Field label="Source" hint="Where the price came from">
              <Input value={source} onChange={(e) => setSource(e.target.value)} placeholder="Provider pricing page, contract…" maxLength={300} />
            </Field>
          </div>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              Save price
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
