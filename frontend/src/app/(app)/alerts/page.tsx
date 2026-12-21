"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BellRing, CheckCheck, FlaskConical, MoreHorizontal, Pencil, Play, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { EmptyState, ErrorState, KV, LoadingRows, Mono, PageHeader, SeverityBadge, StatusBadge, toastError } from "@/components/common";
import { JsonView } from "@/components/json-view";
import { StatStrip } from "@/components/stat-strip";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter, Menu, MenuContent, MenuItem, MenuSeparator, MenuTrigger, Select } from "@/components/ui/overlays";
import { Badge, Panel, Skeleton, Switch, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { ApiError, del, get, patch, post } from "@/lib/api/client";
import type { AlertEvent, AlertRule, AlertRuleIn, AlertSummary, AlertTest, Experiment, Page, Provider } from "@/lib/api/types";
import { ago, dateTime, metricLabel, ms, num, pct, score, usd } from "@/lib/format";
import { useProjectKey, useWorkspace } from "@/lib/workspace";

// What each alert metric measures, how to show its values, and which side is "bad".
const METRICS: Record<string, { label: string; describe: string; fmt: (v: number | null | undefined) => string; op: "gt" | "lt"; threshold: number; unit?: string; runBased?: boolean }> = {
  latency_p95: { label: "Latency p95", describe: "95th percentile trace duration over the window", fmt: ms, op: "gt", threshold: 5000, unit: "ms" },
  latency_avg: { label: "Average latency", describe: "Mean trace duration over the window", fmt: ms, op: "gt", threshold: 3000, unit: "ms" },
  error_rate: { label: "Error rate", describe: "Share of failed traces (0–1) over the window", fmt: (v) => pct(v), op: "gt", threshold: 0.05 },
  cost: { label: "Estimated cost", describe: "Estimated spend in USD over the window", fmt: usd, op: "gt", threshold: 10, unit: "USD" },
  tokens: { label: "Tokens", describe: "Total tokens over the window", fmt: (v) => num(v), op: "gt", threshold: 1_000_000 },
  eval_score: { label: "Evaluation score", describe: "Worst variant's mean score (0–1) when an evaluation run completes", fmt: score, op: "lt", threshold: 0.7, runBased: true },
  regression: { label: "Regression", describe: "Fires when a run regresses against its experiment baseline", fmt: (v) => (v == null ? "—" : v.toFixed(3)), op: "lt", threshold: 0, runBased: true },
  provider_availability: { label: "Provider availability", describe: "Health check of a provider connection: 1 = reachable, 0 = failing", fmt: (v) => (v == null ? "—" : v >= 1 ? "up" : "down"), op: "lt", threshold: 1 },
};
const OPS: Record<string, string> = { gt: ">", gte: "≥", lt: "<", lte: "≤" };
const metricMeta = (m: string) => METRICS[m] ?? { label: m, describe: "", fmt: (v: number | null | undefined) => String(v ?? "—"), op: "gt" as const, threshold: 0 };

export default function AlertsPage() {
  return (
    <React.Suspense fallback={<Skeleton className="h-96" />}>
      <Alerts />
    </React.Suspense>
  );
}

function Alerts() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { can } = useWorkspace();
  const tab = params.get("tab") === "rules" ? "rules" : "events";
  const summary = useQuery({ queryKey: useProjectKey("alerts", "summary"), queryFn: () => get<AlertSummary>("/alerts/summary") });
  const [creating, setCreating] = React.useState(false);
  const s = summary.data;

  return (
    <>
      <PageHeader
        title="Alerts"
        description="Rules watch latency, errors, spend, provider health and evaluation quality. Incidents open when a rule's threshold is crossed."
        actions={
          can("alerts:write") && (
            <Button variant="primary" onClick={() => setCreating(true)}>
              <Plus /> New rule
            </Button>
          )
        }
      />
      <StatStrip
        loading={summary.isLoading}
        className="xl:grid-cols-5"
        stats={[
          { label: "Open", value: num(s?.open), hint: s ? `${s.by_severity.critical ?? 0} critical · ${s.by_severity.warning ?? 0} warning` : undefined },
          { label: "Acknowledged", value: num(s?.acknowledged) },
          { label: "Resolved", value: num(s?.resolved) },
          { label: "Active critical", value: num(s?.by_severity.critical), tooltip: "Open or acknowledged incidents with critical severity" },
          { label: "Rules", value: num(s?.rules) },
        ]}
      />
      <Tabs value={tab} onValueChange={(t) => router.replace(`${pathname}?tab=${t}`, { scroll: false })} className="mt-4">
        <TabsList>
          <TabsTrigger value="events">Incidents</TabsTrigger>
          <TabsTrigger value="rules">Rules</TabsTrigger>
        </TabsList>
        <TabsContent value="events">{tab === "events" && <Events />}</TabsContent>
        <TabsContent value="rules">{tab === "rules" && <Rules onCreate={() => setCreating(true)} />}</TabsContent>
      </Tabs>
      {creating && <RuleDialog onClose={() => setCreating(false)} />}
    </>
  );
}

function useInvalidateAlerts() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["alerts"] });
    qc.invalidateQueries({ queryKey: ["notifications"] });
    qc.invalidateQueries({ queryKey: ["overview"] });
  };
}

// ── Incidents ───────────────────────────────────────────────────────────────
function Events() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const { can } = useWorkspace();
  const invalidate = useInvalidateAlerts();
  const [status, setStatus] = React.useState("active");
  const [severity, setSeverity] = React.useState("all");
  const [page, setPage] = React.useState(1);
  const query = {
    status: status === "active" ? ["open", "acknowledged"] : status === "all" ? undefined : status,
    severity: severity === "all" ? undefined : severity,
    page,
    page_size: 25,
  };
  const events = useQuery({ queryKey: useProjectKey("alerts", "events", query), queryFn: () => get<Page<AlertEvent>>("/alerts", query) });
  const openId = params.get("event");
  const setOpenId = (id: string | null) => router.replace(id ? `${pathname}?event=${id}` : pathname, { scroll: false });

  const transition = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "acknowledge" | "resolve" | "open" }) =>
      action === "open" ? patch<AlertEvent>(`/alerts/${id}`, { status: "open" }) : post<AlertEvent>(`/alerts/${id}/${action}`),
    onSuccess: (e, v) => {
      toast.success(v.action === "acknowledge" ? "Incident acknowledged" : v.action === "resolve" ? "Incident resolved" : "Incident reopened");
      invalidate();
    },
    onError: (e) => toastError(e),
  });

  const pages = events.data ? Math.max(1, Math.ceil(events.data.total / events.data.page_size)) : 1;

  return (
    <Panel>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <Select
          ariaLabel="Status"
          value={status}
          onValueChange={(v) => {
            setStatus(v);
            setPage(1);
          }}
          className="w-40"
          options={[
            { value: "active", label: "Active" },
            { value: "open", label: "Open" },
            { value: "acknowledged", label: "Acknowledged" },
            { value: "resolved", label: "Resolved" },
            { value: "all", label: "All incidents" },
          ]}
        />
        <Select
          ariaLabel="Severity"
          value={severity}
          onValueChange={(v) => {
            setSeverity(v);
            setPage(1);
          }}
          className="w-36"
          options={[
            { value: "all", label: "Any severity" },
            { value: "critical", label: "Critical" },
            { value: "warning", label: "Warning" },
            { value: "info", label: "Info" },
          ]}
        />
        {events.data && <span className="ml-auto text-xs text-subtle">{num(events.data.total)} incidents</span>}
      </div>
      {events.isLoading ? (
        <LoadingRows rows={5} />
      ) : events.isError ? (
        <ErrorState error={events.error} onRetry={() => events.refetch()} />
      ) : !events.data?.items.length ? (
        <EmptyState
          icon={BellRing}
          title={status === "active" ? "No active incidents" : "No incidents match these filters"}
          description="Incidents open when a rule's threshold is crossed. Rules are evaluated every minute by the worker, and evaluation rules run when a run completes."
        />
      ) : (
        <ul>
          {events.data.items.map((e) => (
            <li key={e.id} className="flex items-start gap-3 border-b border-line px-4 py-3 last:border-0">
              <div className="w-20 shrink-0 pt-0.5">
                <SeverityBadge severity={e.severity} />
              </div>
              <button type="button" onClick={() => setOpenId(e.id)} className="min-w-0 flex-1 cursor-pointer text-left">
                <span className="flex flex-wrap items-center gap-2">
                  <span className="font-medium hover:underline">{e.rule_name}</span>
                  <StatusBadge status={e.status} />
                  {e.is_demo && <Badge tone="outline">demo</Badge>}
                </span>
                <span className="mt-0.5 block text-sm text-muted">{e.message}</span>
                <span className="mt-1 block text-xs text-subtle">
                  {metricMeta(e.metric).label}: {metricMeta(e.metric).fmt(e.observed_value)} {OPS[e.operator]} {metricMeta(e.metric).fmt(e.threshold)} · triggered {ago(e.triggered_at)}
                  {e.acknowledged_by_email && ` · acknowledged by ${e.acknowledged_by_email}`}
                </span>
              </button>
              {can("alerts:ack") && e.status !== "resolved" && (
                <div className="flex shrink-0 gap-1.5">
                  {e.status === "open" && (
                    <Button size="sm" variant="secondary" loading={transition.isPending && transition.variables?.id === e.id && transition.variables.action === "acknowledge"} onClick={() => transition.mutate({ id: e.id, action: "acknowledge" })}>
                      Acknowledge
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" loading={transition.isPending && transition.variables?.id === e.id && transition.variables.action === "resolve"} onClick={() => transition.mutate({ id: e.id, action: "resolve" })}>
                    <CheckCheck /> Resolve
                  </Button>
                </div>
              )}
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
      {openId && <EventDialog id={openId} onClose={() => setOpenId(null)} onTransition={(action) => transition.mutate({ id: openId, action })} pending={transition.isPending} />}
    </Panel>
  );
}

function EventDialog({ id, onClose, onTransition, pending }: { id: string; onClose: () => void; onTransition: (a: "acknowledge" | "resolve" | "open") => void; pending: boolean }) {
  const { can } = useWorkspace();
  // There is no single-event GET; the incident list is small, so look it up from the most recent page of all statuses.
  const events = useQuery({ queryKey: useProjectKey("alerts", "events", "lookup", id), queryFn: () => get<Page<AlertEvent>>("/alerts", { page_size: 100 }) });
  const e = events.data?.items.find((x) => x.id === id);
  const ctx = (e?.context ?? {}) as Record<string, unknown>;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={e ? e.rule_name : "Incident"} description={e?.message} wide>
        {events.isLoading ? (
          <LoadingRows rows={4} />
        ) : !e ? (
          <p className="text-sm text-subtle">This incident was not found. It may belong to another project or be older than the last 100 incidents.</p>
        ) : (
          <>
            <div className="mb-4 flex flex-wrap gap-2">
              <SeverityBadge severity={e.severity} />
              <StatusBadge status={e.status} />
              {Boolean(ctx.auto_resolved) && <Badge>auto-resolved</Badge>}
              {Boolean(ctx.is_simulated) && <Badge tone="outline">from a simulated run</Badge>}
            </div>
            <KV
              items={[
                ["Metric", metricMeta(e.metric).label],
                ["Observed", <Mono key="o">{metricMeta(e.metric).fmt(e.observed_value)}</Mono>],
                ["Condition", <Mono key="c">{`${OPS[e.operator]} ${metricMeta(e.metric).fmt(e.threshold)}`}</Mono>],
                ["Triggered", dateTime(e.triggered_at)],
                ["Acknowledged", e.acknowledged_at ? `${dateTime(e.acknowledged_at)}${e.acknowledged_by_email ? ` by ${e.acknowledged_by_email}` : ""}` : "—"],
                ["Resolved", e.resolved_at ? `${dateTime(e.resolved_at)}${e.resolved_by_email ? ` by ${e.resolved_by_email}` : ""}` : "—"],
              ]}
            />
            {typeof ctx.run_id === "string" && (
              <Link href={`/evaluations/${ctx.run_id}`} className="mt-3 inline-block text-sm text-accent hover:underline">
                Open evaluation run {typeof ctx.run_name === "string" ? `“${ctx.run_name}”` : ""}
              </Link>
            )}
            <h3 className="mt-4 mb-2 text-xs font-medium text-muted">Context</h3>
            <JsonView value={e.context} />
          </>
        )}
        {e && can("alerts:ack") && (
          <DialogFooter>
            {e.status === "resolved" ? (
              <Button variant="secondary" loading={pending} onClick={() => onTransition("open")}>
                Reopen
              </Button>
            ) : (
              <>
                {e.status === "open" && (
                  <Button variant="secondary" loading={pending} onClick={() => onTransition("acknowledge")}>
                    Acknowledge
                  </Button>
                )}
                <Button variant="primary" loading={pending} onClick={() => onTransition("resolve")}>
                  Resolve
                </Button>
              </>
            )}
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}

// ── Rules ───────────────────────────────────────────────────────────────────
function Rules({ onCreate }: { onCreate: () => void }) {
  const { can } = useWorkspace();
  const invalidate = useInvalidateAlerts();
  const rules = useQuery({ queryKey: useProjectKey("alerts", "rules"), queryFn: () => get<AlertRule[]>("/alerts/rules") });
  const [editing, setEditing] = React.useState<AlertRule | null>(null);
  const [tested, setTested] = React.useState<Record<string, AlertTest>>({});

  const toggle = useMutation({
    mutationFn: (r: AlertRule) => patch<AlertRule>(`/alerts/rules/${r.id}`, { enabled: !r.enabled }),
    onSuccess: (r) => {
      toast.success(r.enabled ? "Rule enabled" : "Rule paused");
      invalidate();
    },
    onError: (e) => toastError(e),
  });
  const test = useMutation({
    mutationFn: (r: AlertRule) => post<AlertTest>(`/alerts/rules/${r.id}/test`),
    onSuccess: (res, r) => setTested((t) => ({ ...t, [r.id]: res })),
    onError: (e) => toastError(e),
  });
  const evaluate = useMutation({
    mutationFn: (r: AlertRule) => post<AlertEvent | null>(`/alerts/rules/${r.id}/evaluate`),
    onSuccess: (ev) => {
      toast.success(ev ? "Threshold crossed: incident opened" : "Evaluated: no incident opened");
      invalidate();
    },
    onError: (e) => toastError(e),
  });

  if (rules.isLoading) return <Panel><LoadingRows rows={5} /></Panel>;
  if (rules.isError) return <Panel><ErrorState error={rules.error} onRetry={() => rules.refetch()} /></Panel>;
  if (!rules.data?.length)
    return (
      <Panel>
        <EmptyState
          icon={BellRing}
          title="No alert rules yet"
          description="Create a rule to be notified when latency, error rate, spend or evaluation quality crosses a threshold."
          action={can("alerts:write") ? <Button variant="primary" onClick={onCreate}><Plus /> New rule</Button> : undefined}
        />
      </Panel>
    );

  return (
    <Panel>
      <ul>
        {rules.data.map((r) => {
          const m = metricMeta(r.metric);
          const t = tested[r.id];
          return (
            <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-4 py-3 last:border-0">
              <Switch checked={r.enabled} disabled={!can("alerts:write") || toggle.isPending} onCheckedChange={() => toggle.mutate(r)} aria-label={r.enabled ? `Pause ${r.name}` : `Enable ${r.name}`} />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={r.enabled ? "font-medium" : "font-medium text-subtle"}>{r.name}</span>
                  <SeverityBadge severity={r.severity} />
                  {!r.enabled && <Badge>paused</Badge>}
                </div>
                <p className="mt-0.5 text-xs text-muted">
                  <Mono>
                    {m.label} {OPS[r.operator]} {m.fmt(r.threshold)}
                  </Mono>
                  {m.runBased ? " · checked when an evaluation run completes" : ` · over the last ${r.window_minutes >= 60 ? `${r.window_minutes / 60} h` : `${r.window_minutes} min`}`}
                  {r.cooldown_minutes > 0 && ` · ${r.cooldown_minutes} min cooldown`}
                  {(r.configuration as { environment?: string }).environment && ` · env ${(r.configuration as { environment?: string }).environment}`}
                  {(r.configuration as { model?: string }).model && ` · model ${(r.configuration as { model?: string }).model}`}
                  {(r.configuration as { metric_name?: string }).metric_name && ` · ${metricLabel((r.configuration as { metric_name?: string }).metric_name!)}`}
                </p>
              </div>
              <div className="text-right text-xs">
                {t ? (
                  <span className={t.breached ? "text-crit" : "text-good"}>
                    Now {m.fmt(t.observed_value)} · {t.breached ? "would fire" : "within threshold"}
                    {t.observed_value == null && typeof t.context.reason === "string" && <span className="block text-subtle">{t.context.reason}</span>}
                  </span>
                ) : (
                  <span className="text-subtle">
                    Last value {m.fmt(r.last_observed_value)}
                    <span className="block">{r.last_evaluated_at ? `checked ${ago(r.last_evaluated_at)}` : "not checked yet"}</span>
                  </span>
                )}
              </div>
              <div className="flex gap-1">
                {!m.runBased && (
                  <Button size="sm" variant="ghost" loading={test.isPending && test.variables?.id === r.id} onClick={() => test.mutate(r)} title="Measure the current value without opening an incident">
                    <FlaskConical /> Test
                  </Button>
                )}
                {can("alerts:write") && (
                  <Menu>
                    <MenuTrigger asChild>
                      <Button size="icon-sm" variant="ghost" aria-label={`Actions for ${r.name}`}>
                        <MoreHorizontal />
                      </Button>
                    </MenuTrigger>
                    <MenuContent>
                      <MenuItem onSelect={() => setEditing(r)}>
                        <Pencil /> Edit
                      </MenuItem>
                      {!m.runBased && (
                        <MenuItem onSelect={() => evaluate.mutate(r)}>
                          <Play /> Evaluate now
                        </MenuItem>
                      )}
                      <MenuSeparator />
                      <DeleteRule rule={r} onDone={invalidate} />
                    </MenuContent>
                  </Menu>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {editing && <RuleDialog rule={editing} onClose={() => setEditing(null)} />}
    </Panel>
  );
}

function DeleteRule({ rule, onDone }: { rule: AlertRule; onDone: () => void }) {
  return (
    <Confirm
      trigger={
        <MenuItem destructive onSelect={(e) => e.preventDefault()}>
          <Trash2 /> Delete
        </MenuItem>
      }
      title={`Delete “${rule.name}”?`}
      description="The rule and its incident history are removed. This cannot be undone."
      confirmLabel="Delete rule"
      onConfirm={async () => {
        try {
          await del(`/alerts/rules/${rule.id}`);
          toast.success("Rule deleted");
          onDone();
        } catch (e) {
          toastError(e);
        }
      }}
    />
  );
}

// ── Create / edit ───────────────────────────────────────────────────────────
type RuleForm = {
  name: string;
  description: string;
  metric: string;
  operator: string;
  threshold: string;
  window_minutes: string;
  severity: string;
  cooldown_minutes: string;
  environment: string;
  model: string;
  provider_connection_id: string;
  metric_name: string;
  experiment_id: string;
  min_requests: string;
  auto_resolve: boolean;
};

function RuleDialog({ rule, onClose }: { rule?: AlertRule; onClose: () => void }) {
  const { environments } = useWorkspace();
  const invalidate = useInvalidateAlerts();
  const cfg = (rule?.configuration ?? {}) as Record<string, unknown>;
  const [f, setF] = React.useState<RuleForm>({
    name: rule?.name ?? "",
    description: rule?.description ?? "",
    metric: rule?.metric ?? "latency_p95",
    operator: rule?.operator ?? "gt",
    threshold: String(rule?.threshold ?? METRICS.latency_p95.threshold),
    window_minutes: String(rule?.window_minutes ?? 60),
    severity: rule?.severity ?? "warning",
    cooldown_minutes: String(rule?.cooldown_minutes ?? 30),
    environment: (cfg.environment as string) ?? "",
    model: (cfg.model as string) ?? "",
    provider_connection_id: (cfg.provider_connection_id as string) ?? "",
    metric_name: (cfg.metric_name as string) ?? "",
    experiment_id: (cfg.experiment_id as string) ?? "",
    min_requests: cfg.min_requests != null ? String(cfg.min_requests) : "",
    auto_resolve: (cfg.auto_resolve as boolean | undefined) ?? true,
  });
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const set = <K extends keyof RuleForm>(k: K, v: RuleForm[K]) => setF((p) => ({ ...p, [k]: v }));
  const meta = metricMeta(f.metric);
  const providers = useQuery({ queryKey: useProjectKey("providers"), queryFn: () => get<Provider[]>("/providers"), enabled: f.metric === "provider_availability" });
  const experiments = useQuery({ queryKey: useProjectKey("experiments", "all"), queryFn: () => get<Page<Experiment>>("/experiments", { page_size: 100 }), enabled: !!meta.runBased });

  const save = useMutation({
    mutationFn: () => {
      const configuration = {
        environment: f.environment || null,
        model: f.model || null,
        provider_connection_id: f.provider_connection_id || null,
        metric_name: f.metric_name || null,
        experiment_id: f.experiment_id || null,
        min_requests: f.min_requests ? Number(f.min_requests) : null,
        auto_resolve: f.auto_resolve,
        channels: ((cfg.channels as string[] | undefined) ?? ["in_app"]) as ("in_app" | "webhook" | "email")[],
      };
      const body = {
        name: f.name.trim(),
        description: f.description,
        operator: f.operator,
        threshold: Number(f.threshold),
        window_minutes: Number(f.window_minutes),
        severity: f.severity,
        cooldown_minutes: Number(f.cooldown_minutes),
        configuration,
      };
      return rule ? patch<AlertRule>(`/alerts/rules/${rule.id}`, body) : post<AlertRule>("/alerts", { ...body, metric: f.metric, enabled: true } as AlertRuleIn);
    },
    onSuccess: () => {
      toast.success(rule ? "Rule saved" : "Rule created");
      invalidate();
      onClose();
    },
    onError: (e) => {
      if (e instanceof ApiError && Object.keys(e.fieldErrors).length) setErrors(e.fieldErrors);
      toastError(e);
    },
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!f.name.trim()) errs.name = "Give the rule a name";
    if (f.threshold === "" || Number.isNaN(Number(f.threshold))) errs.threshold = "Enter a number";
    else if ((f.metric === "error_rate" || f.metric === "eval_score") && (Number(f.threshold) < 0 || Number(f.threshold) > 1)) errs.threshold = "Use a value between 0 and 1";
    if (!(Number(f.window_minutes) >= 1)) errs.window_minutes = "At least 1 minute";
    if (f.metric === "provider_availability" && !f.provider_connection_id) errs["configuration.provider_connection_id"] = "Choose a provider";
    setErrors(errs);
    if (!Object.keys(errs).length) save.mutate();
  };

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={rule ? "Edit alert rule" : "New alert rule"} description="An incident opens when the measured value crosses the threshold." wide>
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2" noValidate>
          <Field label="Name" error={errors.name} className="sm:col-span-2">
            <Input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="p95 latency above 5 s in production" maxLength={160} autoFocus />
          </Field>
          <Field label="Metric" hint={meta.describe} error={errors.metric}>
            <NativeSelect
              value={f.metric}
              disabled={!!rule}
              onChange={(e) => {
                const m = metricMeta(e.target.value);
                setF((p) => ({ ...p, metric: e.target.value, operator: m.op, threshold: String(m.threshold) }));
              }}
            >
              {Object.entries(METRICS).map(([k, m]) => (
                <option key={k} value={k}>
                  {m.label}
                </option>
              ))}
            </NativeSelect>
          </Field>
          <div className="grid grid-cols-[88px_1fr] gap-2">
            <Field label="Condition">
              <NativeSelect value={f.operator} onChange={(e) => set("operator", e.target.value)}>
                {Object.entries(OPS).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label={`Threshold${meta.unit ? ` (${meta.unit})` : ""}`} error={errors.threshold}>
              <Input type="number" step="any" inputMode="decimal" value={f.threshold} onChange={(e) => set("threshold", e.target.value)} />
            </Field>
          </div>
          {!meta.runBased && (
            <Field label="Window (minutes)" hint="How far back each check looks" error={errors.window_minutes}>
              <Input type="number" min={1} value={f.window_minutes} onChange={(e) => set("window_minutes", e.target.value)} />
            </Field>
          )}
          <Field label="Severity">
            <NativeSelect value={f.severity} onChange={(e) => set("severity", e.target.value)}>
              <option value="info">Info</option>
              <option value="warning">Warning</option>
              <option value="critical">Critical</option>
            </NativeSelect>
          </Field>
          <Field label="Cooldown (minutes)" hint="Don't open another incident while one is active this recently" error={errors.cooldown_minutes}>
            <Input type="number" min={0} value={f.cooldown_minutes} onChange={(e) => set("cooldown_minutes", e.target.value)} />
          </Field>
          {["latency_p95", "latency_avg", "error_rate", "cost", "tokens"].includes(f.metric) && (
            <>
              <Field label="Environment" hint="Leave empty for all">
                <NativeSelect value={f.environment} onChange={(e) => set("environment", e.target.value)}>
                  <option value="">All environments</option>
                  {environments.map((env) => (
                    <option key={env.id} value={env.name}>
                      {env.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <Field label="Model" hint="Exact model name; leave empty for all">
                <Input value={f.model} onChange={(e) => set("model", e.target.value)} placeholder="gpt-4o-mini" />
              </Field>
              <Field label="Minimum requests" hint="Skip checks with less traffic than this (default 5; 1 for cost and tokens)">
                <Input type="number" min={1} value={f.min_requests} onChange={(e) => set("min_requests", e.target.value)} />
              </Field>
            </>
          )}
          {f.metric === "provider_availability" && (
            <Field label="Provider connection" error={errors["configuration.provider_connection_id"]}>
              <NativeSelect value={f.provider_connection_id} onChange={(e) => set("provider_connection_id", e.target.value)}>
                <option value="">Choose a provider…</option>
                {providers.data?.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.provider})
                  </option>
                ))}
              </NativeSelect>
            </Field>
          )}
          {meta.runBased && (
            <>
              <Field label="Metric name" hint="An evaluator name such as faithfulness; leave empty for any metric">
                <Input value={f.metric_name} onChange={(e) => set("metric_name", e.target.value)} placeholder="faithfulness" />
              </Field>
              <Field label="Experiment" hint="Only runs in this experiment; leave empty for all runs">
                <NativeSelect value={f.experiment_id} onChange={(e) => set("experiment_id", e.target.value)}>
                  <option value="">Any run</option>
                  {experiments.data?.items.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            </>
          )}
          <Field label="Description" className="sm:col-span-2">
            <Textarea value={f.description} onChange={(e) => set("description", e.target.value)} placeholder="What should whoever responds check first?" rows={2} maxLength={2000} />
          </Field>
          {!meta.runBased && (
            <label className="flex items-center gap-2 text-sm sm:col-span-2">
              <Switch checked={f.auto_resolve} onCheckedChange={(v) => set("auto_resolve", v)} />
              Resolve incidents automatically when the value recovers
            </label>
          )}
          <DialogFooter className="sm:col-span-2">
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              {rule ? "Save rule" : "Create rule"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
