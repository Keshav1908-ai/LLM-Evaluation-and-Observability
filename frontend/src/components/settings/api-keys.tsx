"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, KeyRound, Plus } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { CopyButton, EmptyState, ErrorState, LoadingRows, Mono, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge, Checkbox } from "@/components/ui/primitives";
import { del, get, post } from "@/lib/api/client";
import type { ApiKey, ApiKeyCreated } from "@/lib/api/types";
import { ago, date } from "@/lib/format";
import { useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, SettingsTable, Td } from "./shared";

const SCOPES = [
  { key: "ingest", label: "Ingest", hint: "Send traces and spans (what the SDK needs)" },
  { key: "read", label: "Read", hint: "Query traces, analytics and evaluation results" },
  { key: "prompts", label: "Prompts", hint: "Fetch and render managed prompt versions" },
] as const;

function keyState(k: ApiKey): { label: string; tone: "good" | "neutral" | "crit" | "warn" } {
  if (k.revoked_at) return { label: "Revoked", tone: "neutral" };
  if (k.expires_at && new Date(k.expires_at).getTime() < Date.now()) return { label: "Expired", tone: "crit" };
  if (k.expires_at && new Date(k.expires_at).getTime() - Date.now() < 7 * 864e5) return { label: "Expires soon", tone: "warn" };
  return { label: "Active", tone: "good" };
}

export function ApiKeySettings() {
  const { project, can } = useWorkspace();
  const qc = useQueryClient();
  const manage = can("api_keys:manage");
  const key = ["api-keys", project.id];
  const keys = useQuery({ queryKey: key, queryFn: () => get<ApiKey[]>(`/projects/${project.id}/api-keys`), enabled: manage });
  const [creating, setCreating] = React.useState(false);
  const [showRevoked, setShowRevoked] = React.useState(false);
  if (!manage)
    return (
      <Section title="API keys">
        <div className="p-4">
          <ReadOnlyNote>Only project owners can view and create API keys.</ReadOnlyNote>
        </div>
      </Section>
    );
  const visible = keys.data?.filter((k) => showRevoked || !k.revoked_at) ?? [];
  const revokedCount = keys.data?.filter((k) => k.revoked_at).length ?? 0;
  return (
    <div className="space-y-4">
      <Section
        title="API keys"
        description={`Project-scoped keys for the SDK and REST API. Keys are stored as SHA-256 hashes; the full key is shown once at creation.`}
        actions={
          <Button variant="primary" size="sm" onClick={() => setCreating(true)}>
            <Plus /> Create key
          </Button>
        }
      >
        {keys.isLoading ? (
          <LoadingRows rows={3} className="p-4" />
        ) : keys.isError ? (
          <ErrorState error={keys.error} onRetry={() => keys.refetch()} className="m-4" />
        ) : !keys.data!.length ? (
          <EmptyState icon={KeyRound} title="No API keys yet" description="Create an ingest key to send traces from your application with the Python SDK." action={<Button variant="primary" onClick={() => setCreating(true)}>Create key</Button>} />
        ) : (
          <>
            <SettingsTable head={["Name", "Key", "Scopes", "Last used", "Expires", "Status", ""]}>
              {visible.map((k) => {
                const st = keyState(k);
                return (
                  <tr key={k.id} className={k.revoked_at ? "opacity-60" : undefined}>
                    <Td className="font-medium">{k.name}</Td>
                    <Td>
                      <Mono className="text-xs text-muted">{k.prefix}…</Mono>
                    </Td>
                    <Td>
                      <div className="flex flex-wrap gap-1">
                        {k.scopes.map((s) => (
                          <Badge key={s} tone="outline">
                            {s}
                          </Badge>
                        ))}
                      </div>
                    </Td>
                    <Td className="text-xs text-muted">{k.last_used_at ? ago(k.last_used_at) : "Never"}</Td>
                    <Td className="text-xs text-muted">{k.expires_at ? date(k.expires_at) : "Never"}</Td>
                    <Td>
                      <Badge tone={st.tone}>{st.label}</Badge>
                    </Td>
                    <Td>
                      {!k.revoked_at && (
                        <Confirm
                          trigger={
                            <Button variant="danger-ghost" size="sm">
                              Revoke
                            </Button>
                          }
                          title={`Revoke ${k.name}?`}
                          description="Requests using this key start failing with 401 immediately. This can't be undone."
                          confirmLabel="Revoke key"
                          onConfirm={async () => {
                            try {
                              await del(`/projects/${project.id}/api-keys/${k.id}`);
                              toast.success(`${k.name} revoked`);
                              qc.invalidateQueries({ queryKey: key });
                            } catch (e) {
                              toastError(e);
                            }
                          }}
                        />
                      )}
                    </Td>
                  </tr>
                );
              })}
            </SettingsTable>
            {revokedCount > 0 && (
              <div className="border-t border-line px-4 py-2">
                <Button variant="link" size="sm" onClick={() => setShowRevoked(!showRevoked)}>
                  {showRevoked ? "Hide" : "Show"} {revokedCount} revoked
                </Button>
              </div>
            )}
          </>
        )}
      </Section>
      <Section title="Send your first trace" description="Install the SDK from this repository and point it at this server.">
        <pre className="overflow-x-auto border-b border-line p-4 font-mono text-xs leading-relaxed text-muted">{`# shell
pip install -e ./llminsight-sdk
export LLMINSIGHT_API_KEY="lli_…"            # an ingest key from above
export LLMINSIGHT_HOST="http://127.0.0.1:8000"  # the API server, not this web app`}</pre>
        <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-muted">{`# app.py
import llminsight

llminsight.init(environment="development")

@llminsight.observe(type="llm")
def answer(question: str) -> str:
    ...`}</pre>
      </Section>
      {creating && <CreateKeyDialog onClose={() => setCreating(false)} onCreated={() => qc.invalidateQueries({ queryKey: key })} />}
    </div>
  );
}

function CreateKeyDialog({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const { project } = useWorkspace();
  const [name, setName] = React.useState("");
  const [scopes, setScopes] = React.useState<string[]>(["ingest"]);
  const [expires, setExpires] = React.useState("90");
  const [created, setCreated] = React.useState<ApiKeyCreated | null>(null);
  const create = useMutation({
    mutationFn: () => post<ApiKeyCreated>(`/projects/${project.id}/api-keys`, { name: name.trim(), scopes, expires_in_days: expires ? Number(expires) : null }),
    onSuccess: (k) => {
      setCreated(k);
      onCreated();
    },
    onError: (e) => toastError(e),
  });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={created ? "Copy your new key" : "Create API key"} description={created ? undefined : `For project ${project.name}.`}>
        {created ? (
          <div className="grid gap-4">
            <div className="flex items-start gap-2 rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-sm text-warn">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>This is the only time the full key is shown. Store it in a secret manager or your .env file.</span>
            </div>
            <div className="flex items-center gap-2 rounded-md border border-line bg-sunken p-2">
              <code data-testid="new-api-key" className="min-w-0 flex-1 font-mono text-xs break-all select-all">
                {created.key}
              </code>
              <CopyButton value={created.key} label="Copy key" />
            </div>
            <DialogFooter>
              <Button variant="primary" onClick={onClose}>
                I&apos;ve stored it
              </Button>
            </DialogFooter>
          </div>
        ) : (
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              create.mutate();
            }}
          >
            <Field label="Name" hint="Where it's used, e.g. support-bot production">
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus maxLength={120} required />
            </Field>
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-xs font-medium text-muted">Scopes</legend>
              {SCOPES.map((s) => (
                <label key={s.key} className="flex cursor-pointer items-start gap-2.5 text-sm">
                  <Checkbox
                    className="mt-0.5"
                    checked={scopes.includes(s.key)}
                    onCheckedChange={(c) => setScopes(c ? [...scopes, s.key] : scopes.filter((x) => x !== s.key))}
                  />
                  <span>
                    {s.label}
                    <span className="block text-xs text-subtle">{s.hint}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <Field label="Expires">
              <NativeSelect value={expires} onChange={(e) => setExpires(e.target.value)}>
                <option value="30">In 30 days</option>
                <option value="90">In 90 days</option>
                <option value="365">In 1 year</option>
                <option value="">Never</option>
              </NativeSelect>
            </Field>
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" loading={create.isPending} disabled={!name.trim() || !scopes.length}>
                Create key
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
