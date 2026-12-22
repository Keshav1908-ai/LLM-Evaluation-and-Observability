"use client";

import { useMutation } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, Textarea } from "@/components/ui/form";
import { Confirm } from "@/components/ui/overlays";
import { Checkbox, Switch } from "@/components/ui/primitives";
import { ApiError, post } from "@/lib/api/client";
import type { ProjectSettings } from "@/lib/api/types";
import { dateTime } from "@/lib/format";
import { useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, useProjectSettings } from "./shared";

type Rule = ProjectSettings["redaction"]["rules"][number];
const RULES: { key: Rule; label: string; example: string }[] = [
  { key: "api_key", label: "API keys and tokens", example: "sk-…, pk-…, lli_…, AKIA…, ghp_…, xoxb-…" },
  { key: "credit_card", label: "Credit card numbers", example: "13–16 digits, spaces or dashes allowed" },
  { key: "email", label: "Email addresses", example: "jane@corp.com" },
  { key: "phone", label: "Phone numbers", example: "+1 415 555 0100" },
  { key: "ip_address", label: "IPv4 addresses", example: "203.0.113.7" },
];

export function DataSettings() {
  const { query } = useProjectSettings();
  const { project } = useWorkspace();
  if (query.isLoading) return <LoadingRows rows={6} />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  return <DataForm key={project.id + JSON.stringify(query.data)} initial={query.data!} />;
}

function DataForm({ initial }: { initial: ProjectSettings }) {
  const { project, can } = useWorkspace();
  const manage = can("project:manage");
  const { save } = useProjectSettings();
  const [s, setS] = React.useState<ProjectSettings>(initial);
  const [keysText, setKeysText] = React.useState(initial.redaction.redact_keys.join(", "));
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const red = s.redaction;
  const setRed = (patch: Partial<ProjectSettings["redaction"]>) => setS({ ...s, redaction: { ...red, ...patch } });
  const dirty = JSON.stringify({ ...s, redaction: { ...red, redact_keys: parseKeys(keysText) } }) !== JSON.stringify(initial);

  const retention = useMutation({
    mutationFn: () =>
      post<{ deleted_traces: number; cutoff: string; details?: { deleted_evaluation_runs?: number } }>(`/projects/${project.id}/retention/run`),
    onSuccess: (r) => {
      const runs = r.details?.deleted_evaluation_runs ?? 0;
      toast.success(
        `Deleted ${r.deleted_traces.toLocaleString()} traces older than ${dateTime(r.cutoff)}` +
          (runs ? ` and ${runs.toLocaleString()} evaluation run${runs === 1 ? "" : "s"}` : ""),
      );
    },
    onError: (e) => toastError(e),
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!(s.retention_days >= 1 && s.retention_days <= 3650)) errs.retention_days = "Between 1 and 3650 days";
    const evalDays = s.evaluation_retention_days;
    if (evalDays != null && !(evalDays >= 1 && evalDays <= 3650)) errs.evaluation_retention_days = "Between 1 and 3650 days";
    red.custom_patterns.forEach((p, i) => {
      if (!p.name.trim()) errs[`p${i}name`] = "Name required";
      try {
        new RegExp(p.pattern);
      } catch {
        errs[`p${i}pattern`] = "Not a valid regular expression";
      }
      if (!p.pattern) errs[`p${i}pattern`] = "Pattern required";
    });
    setErrors(errs);
    if (Object.keys(errs).length) return;
    save.mutate({ ...s, redaction: { ...red, redact_keys: parseKeys(keysText) } }, {
      onError: (err) => err instanceof ApiError && setErrors(err.fieldErrors),
    });
  };

  return (
    <form className="space-y-4" onSubmit={submit} noValidate>
      <fieldset disabled={!manage} className="space-y-4">
        <Section title="Retention" description="Data older than these windows is deleted by the scheduled retention job (or right now with the button below). Datasets and prompts are never deleted by retention.">
          <div className="grid max-w-2xl gap-4 p-4">
            <div className="flex flex-wrap items-end gap-4">
              <Field label="Keep traces for (days)" error={errors.retention_days} className="w-48">
                <Input type="number" min={1} max={3650} value={s.retention_days} onChange={(e) => setS({ ...s, retention_days: Number(e.target.value) })} />
              </Field>
              <Field
                label="Keep evaluation runs for (days)"
                hint="Empty keeps them forever. Baseline runs are always kept."
                error={errors.evaluation_retention_days}
                className="w-64"
              >
                <Input
                  type="number"
                  min={1}
                  max={3650}
                  placeholder="Forever"
                  value={s.evaluation_retention_days ?? ""}
                  onChange={(e) => setS({ ...s, evaluation_retention_days: e.target.value === "" ? null : Number(e.target.value) })}
                />
              </Field>
              {manage && (
                <Confirm
                  trigger={
                    <Button type="button" variant="secondary" disabled={dirty}>
                      Apply retention now
                    </Button>
                  }
                  title="Delete old data now?"
                  description={
                    `Every trace in ${project.name} older than ${initial.retention_days} days is permanently deleted` +
                    (initial.evaluation_retention_days
                      ? `, along with finished evaluation runs older than ${initial.evaluation_retention_days} days (except baselines).`
                      : ".")
                  }
                  confirmLabel="Delete old traces"
                  onConfirm={() => retention.mutateAsync().then(() => undefined)}
                />
              )}
            </div>
            <label className="flex items-start gap-3 text-sm">
              <Switch checked={s.store_payloads} onCheckedChange={(v) => setS({ ...s, store_payloads: v })} className="mt-0.5" />
              <span>
                Store inputs and outputs
                <span className="block text-xs text-subtle">When off, traces keep timing, tokens, cost, status and metadata, but prompts and completions are dropped at ingest.</span>
              </span>
            </label>
          </div>
        </Section>

        <Section title="Redaction" description="Applied at ingest, before anything is written to the database. Matches are replaced with [REDACTED:rule]. Existing traces are not rewritten.">
          <div className="grid gap-5 p-4">
            <label className="flex items-center gap-3 text-sm">
              <Switch checked={red.enabled} onCheckedChange={(v) => setRed({ enabled: v })} />
              Redact sensitive data in trace payloads
            </label>
            <fieldset disabled={!red.enabled} className="grid gap-2 disabled:opacity-60 sm:grid-cols-2">
              <legend className="mb-2 text-xs font-medium text-muted">Built-in detectors</legend>
              {RULES.map((r) => (
                <label key={r.key} className="flex items-start gap-2.5 text-sm">
                  <Checkbox
                    className="mt-0.5"
                    checked={red.rules.includes(r.key)}
                    onCheckedChange={(c) => setRed({ rules: c ? [...red.rules, r.key] : red.rules.filter((x) => x !== r.key) })}
                  />
                  <span>
                    {r.label}
                    <span className="block font-mono text-2xs text-subtle">{r.example}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <Field label="Redact values under these keys" hint="Comma-separated, case-insensitive. Applies to nested JSON keys in inputs, outputs and metadata.">
              <Input value={keysText} onChange={(e) => setKeysText(e.target.value)} disabled={!red.enabled} className="font-mono text-xs" />
            </Field>
            <div className="grid gap-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-muted">Custom patterns</span>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={!red.enabled || red.custom_patterns.length >= 20}
                  onClick={() => setRed({ custom_patterns: [...red.custom_patterns, { name: "", pattern: "" }] })}
                >
                  <Plus /> Add pattern
                </Button>
              </div>
              {red.custom_patterns.length === 0 && <p className="text-xs text-subtle">None. Add a regular expression for internal identifiers such as account numbers. Patterns that backtrack catastrophically are rejected, and any value a pattern cannot finish scanning within the time limit is withheld entirely.</p>}
              {red.custom_patterns.map((p, i) => (
                <div key={i} className="grid items-start gap-2 sm:grid-cols-[10rem_1fr_auto]">
                  <Field label="Name" error={errors[`p${i}name`]}>
                    <Input
                      value={p.name}
                      maxLength={60}
                      onChange={(e) => setRed({ custom_patterns: red.custom_patterns.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) })}
                      placeholder="account_id"
                    />
                  </Field>
                  <Field label="Regular expression" error={errors[`p${i}pattern`]}>
                    <Input
                      value={p.pattern}
                      maxLength={500}
                      className="font-mono text-xs"
                      onChange={(e) => setRed({ custom_patterns: red.custom_patterns.map((x, j) => (j === i ? { ...x, pattern: e.target.value } : x)) })}
                      placeholder="ACC-\d{8}"
                    />
                  </Field>
                  <Button type="button" variant="danger-ghost" size="icon" className="mt-5" aria-label={`Remove pattern ${p.name || i + 1}`} onClick={() => setRed({ custom_patterns: red.custom_patterns.filter((_, j) => j !== i) })}>
                    <Trash2 />
                  </Button>
                </div>
              ))}
            </div>
          </div>
        </Section>
      </fieldset>
      <SaveBar manage={manage} dirty={dirty} pending={save.isPending} />
    </form>
  );
}

function parseKeys(text: string): string[] {
  return [...new Set(text.split(",").map((k) => k.trim().toLowerCase()).filter(Boolean))];
}

function SaveBar({ manage, dirty, pending }: { manage: boolean; dirty: boolean; pending: boolean }) {
  if (!manage) return <ReadOnlyNote>Only project owners can change these settings.</ReadOnlyNote>;
  return (
    <div className="sticky bottom-0 flex items-center justify-end gap-3 border-t border-line bg-bg/90 py-3 backdrop-blur">
      {dirty && <span className="text-xs text-subtle">Unsaved changes</span>}
      <Button type="submit" variant="primary" loading={pending} disabled={!dirty}>
        Save settings
      </Button>
    </div>
  );
}

// ── Notifications ───────────────────────────────────────────────────────────
export function NotificationSettingsPanel() {
  const { query } = useProjectSettings();
  const { project } = useWorkspace();
  if (query.isLoading) return <LoadingRows rows={4} />;
  if (query.isError) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  return <NotificationForm key={project.id + JSON.stringify(query.data!.notifications)} initial={query.data!} />;
}

function NotificationForm({ initial }: { initial: ProjectSettings }) {
  const { can } = useWorkspace();
  const manage = can("project:manage");
  const { save } = useProjectSettings();
  const n = initial.notifications;
  const [inApp, setInApp] = React.useState(n.in_app);
  const [webhook, setWebhook] = React.useState(n.webhook_url ?? "");
  const [emails, setEmails] = React.useState(n.email_recipients.join("\n"));
  const [errors, setErrors] = React.useState<Record<string, string>>({});
  const list = emails.split(/[\s,;]+/).map((e) => e.trim()).filter(Boolean);
  const next = { in_app: inApp, webhook_url: webhook.trim() || null, email_recipients: list };
  const dirty = JSON.stringify(next) !== JSON.stringify({ in_app: n.in_app, webhook_url: n.webhook_url ?? null, email_recipients: n.email_recipients });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (next.webhook_url && !/^https?:\/\/[^\s/]+/.test(next.webhook_url)) errs.webhook_url = "Must be an http:// or https:// URL";
    const bad = list.find((x) => !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(x));
    if (bad) errs.email_recipients = `"${bad}" isn't a valid email`;
    if (list.length > 20) errs.email_recipients = "At most 20 recipients";
    setErrors(errs);
    if (Object.keys(errs).length) return;
    save.mutate(
      { ...initial, notifications: next },
      {
        onError: (err) => {
          if (!(err instanceof ApiError)) return;
          const fe = err.fieldErrors;
          setErrors({ webhook_url: fe["notifications.webhook_url"] ?? fe.webhook_url, email_recipients: fe["notifications.email_recipients"] ?? fe.email_recipients });
        },
      },
    );
  };
  return (
    <form className="space-y-4" onSubmit={submit} noValidate>
      <Section title="Alert notifications" description="Where alert incidents are delivered. Each rule chooses which of these channels it uses.">
        <fieldset disabled={!manage} className="grid max-w-2xl gap-5 p-4">
          <label className="flex items-start gap-3 text-sm">
            <Switch checked={inApp} onCheckedChange={setInApp} className="mt-0.5" />
            <span>
              In-app notifications
              <span className="block text-xs text-subtle">Shown in the bell menu to project owners and developers.</span>
            </span>
          </label>
          <Field label="Webhook URL" error={errors.webhook_url} hint="Receives a JSON POST per incident (type llminsight.alert). Private and loopback addresses are refused unless the server sets WEBHOOK_ALLOW_PRIVATE_NETWORKS=true.">
            <Input value={webhook} onChange={(e) => setWebhook(e.target.value)} placeholder="https://hooks.slack.com/services/…" spellCheck={false} className="font-mono text-xs" />
          </Field>
          <Field label="Email recipients" error={errors.email_recipients} hint="One per line. No mail transport ships with this build, so email deliveries are recorded as skipped on each incident.">
            <Textarea value={emails} onChange={(e) => setEmails(e.target.value)} rows={3} className="font-mono text-xs" placeholder="oncall@company.com" />
          </Field>
        </fieldset>
      </Section>
      <SaveBar manage={manage} dirty={dirty} pending={save.isPending} />
    </form>
  );
}
