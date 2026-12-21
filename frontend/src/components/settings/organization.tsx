"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { MailPlus, Trash2 } from "lucide-react";
import * as React from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, Mono, toastError } from "@/components/common";
import { JsonView } from "@/components/json-view";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge } from "@/components/ui/primitives";
import { ApiError, del, get, patch, post } from "@/lib/api/client";
import type { AuditLog, Invitation, OrgMember, Organization, Page } from "@/lib/api/types";
import { ago, dateTime } from "@/lib/format";
import { useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, SettingsTable, Td } from "./shared";

const ORG_ROLES = ["owner", "admin", "member"] as const;

export function OrganizationSettings() {
  const { organization } = useWorkspace();
  if (!organization) return <ErrorState error={new Error("Organization not found")} />;
  const isAdmin = organization.role === "owner" || organization.role === "admin";
  return (
    <div className="space-y-4">
      <OrgGeneral org={organization} isAdmin={isAdmin} />
      <OrgMembers org={organization} isAdmin={isAdmin} />
      {isAdmin && <Invitations org={organization} />}
      {isAdmin && <AuditLogs org={organization} />}
    </div>
  );
}

function OrgGeneral({ org, isAdmin }: { org: Organization; isAdmin: boolean }) {
  const qc = useQueryClient();
  const [name, setName] = React.useState(org.name);
  const save = useMutation({
    mutationFn: () => patch<Organization>(`/organizations/${org.id}`, { name: name.trim() }, { project: false }),
    onSuccess: () => {
      toast.success("Organization renamed");
      qc.invalidateQueries({ queryKey: ["organizations"] });
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (e) => toastError(e),
  });
  return (
    <Section title="Organization" description={`${org.member_count} members · ${org.project_count} projects · created ${ago(org.created_at)}`}>
      <form
        className="grid max-w-xl gap-4 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-[1fr_12rem]">
          <Field label="Name" hint={isAdmin ? undefined : "Only organization admins can rename it."}>
            <Input value={name} onChange={(e) => setName(e.target.value)} disabled={!isAdmin} minLength={2} maxLength={120} />
          </Field>
          <Field label="Slug">
            <Input value={org.slug} disabled className="font-mono" />
          </Field>
        </div>
        {isAdmin && (
          <div>
            <Button type="submit" variant="primary" loading={save.isPending} disabled={name.trim().length < 2 || name.trim() === org.name}>
              Save
            </Button>
          </div>
        )}
      </form>
    </Section>
  );
}

function OrgMembers({ org, isAdmin }: { org: Organization; isAdmin: boolean }) {
  const { me } = useWorkspace();
  const qc = useQueryClient();
  const members = useQuery({ queryKey: ["org-members", org.id], queryFn: () => get<OrgMember[]>(`/organizations/${org.id}/members`, undefined, { project: false }) });
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["org-members", org.id] });
    qc.invalidateQueries({ queryKey: ["org-invitations", org.id] });
    qc.invalidateQueries({ queryKey: ["organizations"] });
  };
  const setRole = async (m: OrgMember, role: string) => {
    try {
      await patch(`/organizations/${org.id}/members/${m.user_id}`, { role }, { project: false });
      toast.success(`${m.email} is now ${role}`);
      refresh();
    } catch (e) {
      toastError(e, "Couldn't change role");
    }
  };
  return (
    <Section
      title="Members"
      description="Organization roles. Owners and admins manage members, projects and billing-level settings; members see only projects they're added to."
      actions={isAdmin && <InviteDialog org={org} onDone={refresh} />}
    >
      {members.isLoading ? (
        <LoadingRows rows={3} className="p-4" />
      ) : members.isError ? (
        <ErrorState error={members.error} onRetry={() => members.refetch()} className="m-4" />
      ) : (
        <SettingsTable head={["Member", "Role", "Joined", ""]}>
          {members.data!.map((m) => {
            const self = m.user_id === me.user.id;
            return (
              <tr key={m.user_id}>
                <Td>
                  <div className="font-medium">
                    {m.full_name || m.email} {self && <Badge tone="outline">you</Badge>}
                  </div>
                  <div className="text-xs text-subtle">{m.email}</div>
                </Td>
                <Td>
                  {isAdmin && !self ? (
                    <NativeSelect aria-label={`Role for ${m.email}`} value={m.role} onChange={(e) => setRole(m, e.target.value)} className="h-7 w-28 text-xs">
                      {ORG_ROLES.map((r) => (
                        <option key={r} value={r}>
                          {r}
                        </option>
                      ))}
                    </NativeSelect>
                  ) : (
                    <Badge tone={m.role === "member" ? "neutral" : "accent"}>{m.role}</Badge>
                  )}
                </Td>
                <Td className="text-xs whitespace-nowrap text-muted">{ago(m.joined_at)}</Td>
                <Td>
                  {isAdmin && !self && (
                    <Confirm
                      trigger={
                        <Button variant="danger-ghost" size="icon-sm" aria-label={`Remove ${m.email}`}>
                          <Trash2 />
                        </Button>
                      }
                      title={`Remove ${m.email}?`}
                      description="They lose access to every project in this organization immediately. Their past traces, notes and runs are kept."
                      confirmLabel="Remove member"
                      onConfirm={async () => {
                        try {
                          await del(`/organizations/${org.id}/members/${m.user_id}`, { project: false });
                          toast.success("Member removed");
                          refresh();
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
      )}
    </Section>
  );
}

function InviteDialog({ org, onDone }: { org: Organization; onDone: () => void }) {
  const { projects } = useWorkspace();
  const orgProjects = projects.filter((p) => p.organization_id === org.id);
  const [open, setOpen] = React.useState(false);
  const [email, setEmail] = React.useState("");
  const [role, setRole] = React.useState("member");
  const [projectId, setProjectId] = React.useState("");
  const [projectRole, setProjectRole] = React.useState("developer");
  const [error, setError] = React.useState<string>();
  const invite = useMutation({
    mutationFn: () =>
      post<{ status: "added" | "invited"; email: string }>(
        `/organizations/${org.id}/members`,
        { email: email.trim(), role, project_id: projectId || null, project_role: projectId ? projectRole : null },
        { project: false },
      ),
    onSuccess: (r) => {
      toast.success(r.status === "added" ? `${r.email} added to ${org.name}` : `Invitation recorded for ${r.email}. They'll join when they register with this email.`);
      setOpen(false);
      setEmail("");
      onDone();
    },
    onError: (e) => {
      if (e instanceof ApiError && e.fieldErrors.email) setError(e.fieldErrors.email);
      else if (e instanceof ApiError && e.status < 500) setError(e.message);
      else toastError(e);
    },
  });
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button variant="primary" size="sm" onClick={() => setOpen(true)}>
        <MailPlus /> Add member
      </Button>
      <DialogContent title="Add a member" description="Existing users are added right away. Anyone else gets a pending invitation that's applied when they register with this email.">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError(undefined);
            invite.mutate();
          }}
        >
          <Field label="Email" error={error}>
            <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus placeholder="teammate@company.com" />
          </Field>
          <div className="grid gap-4 sm:grid-cols-3">
            <Field label="Organization role">
              <NativeSelect value={role} onChange={(e) => setRole(e.target.value)}>
                {ORG_ROLES.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Also add to project">
              <NativeSelect value={projectId} onChange={(e) => setProjectId(e.target.value)}>
                <option value="">None</option>
                {orgProjects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Project role">
              <NativeSelect value={projectRole} onChange={(e) => setProjectRole(e.target.value)} disabled={!projectId}>
                <option value="owner">owner</option>
                <option value="developer">developer</option>
                <option value="viewer">viewer</option>
              </NativeSelect>
            </Field>
          </div>
          <ReadOnlyNote>Email delivery isn&apos;t configured in this deployment, so no message is sent. Share the sign-up link yourself.</ReadOnlyNote>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={invite.isPending} disabled={!email.trim()}>
              Add member
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Invitations({ org }: { org: Organization }) {
  const qc = useQueryClient();
  const { projects } = useWorkspace();
  const inv = useQuery({ queryKey: ["org-invitations", org.id], queryFn: () => get<Invitation[]>(`/organizations/${org.id}/invitations`, undefined, { project: false }) });
  if (inv.isLoading || !inv.data?.length) return null;
  return (
    <Section title="Pending invitations" description="Applied automatically when the person registers with the invited email.">
      <SettingsTable head={["Email", "Role", "Project", "Invited", ""]}>
        {inv.data.map((i) => (
          <tr key={i.id}>
            <Td>{i.email}</Td>
            <Td>
              <Badge>{i.role}</Badge>
            </Td>
            <Td className="text-xs text-muted">{i.project_id ? `${projects.find((p) => p.id === i.project_id)?.name ?? "Project"} (${i.project_role})` : "—"}</Td>
            <Td className="text-xs text-muted">{ago(i.created_at)}</Td>
            <Td>
              <Confirm
                trigger={
                  <Button variant="danger-ghost" size="sm">
                    Revoke
                  </Button>
                }
                title={`Revoke invitation for ${i.email}?`}
                description="They won't be added when they register."
                confirmLabel="Revoke"
                onConfirm={async () => {
                  try {
                    await del(`/organizations/${org.id}/invitations/${i.id}`, { project: false });
                    toast.success("Invitation revoked");
                    qc.invalidateQueries({ queryKey: ["org-invitations", org.id] });
                  } catch (e) {
                    toastError(e);
                  }
                }}
              />
            </Td>
          </tr>
        ))}
      </SettingsTable>
    </Section>
  );
}

const ACTION_FILTERS = ["", "user", "member", "project", "environment", "provider", "api_key", "pricing", "prompt", "dataset", "evaluation", "experiment", "alert_rule", "trace"];

function AuditLogs({ org }: { org: Organization }) {
  const [action, setAction] = React.useState("");
  const [page, setPage] = React.useState(1);
  const [open, setOpen] = React.useState<string | null>(null);
  const pageSize = 25;
  const logs = useQuery({
    queryKey: ["audit-logs", org.id, action, page],
    queryFn: () => get<Page<AuditLog>>(`/organizations/${org.id}/audit-logs`, { action: action || undefined, page, page_size: pageSize }, { project: false }),
    placeholderData: keepPreviousData,
  });
  const pages = logs.data ? Math.max(1, Math.ceil(logs.data.total / pageSize)) : 1;
  return (
    <Section
      title="Audit log"
      description="Security-relevant actions across the organization. Payload values and secrets are never recorded."
      actions={
        <NativeSelect
          aria-label="Filter by action"
          value={action}
          onChange={(e) => {
            setAction(e.target.value);
            setPage(1);
          }}
          className="h-7 w-40 text-xs"
        >
          {ACTION_FILTERS.map((a) => (
            <option key={a} value={a}>
              {a ? `${a}.*` : "All actions"}
            </option>
          ))}
        </NativeSelect>
      }
    >
      {logs.isLoading ? (
        <LoadingRows rows={5} className="p-4" />
      ) : logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => logs.refetch()} className="m-4" />
      ) : (
        <>
          <SettingsTable head={["When", "Action", "Actor", "Resource", ""]} empty="No audit events match this filter.">
            {logs.data!.items.flatMap((l) => {
              const rows = [
                <tr key={l.id}>
                  <Td className="text-xs whitespace-nowrap text-muted">
                    <span title={dateTime(l.created_at)}>{ago(l.created_at)}</span>
                  </Td>
                  <Td>
                    <Mono className="text-xs">{l.action}</Mono>
                  </Td>
                  <Td className="text-xs">{l.actor_email ?? <span className="text-subtle">{l.actor_type}</span>}</Td>
                  <Td className="max-w-56 truncate text-xs text-muted">
                    {l.resource_type}
                    {l.resource_id && <Mono className="ml-1 text-subtle">{l.resource_id.slice(0, 8)}</Mono>}
                  </Td>
                  <Td>
                    {Object.keys(l.metadata).length > 0 && (
                      <Button variant="ghost" size="sm" aria-expanded={open === l.id} onClick={() => setOpen(open === l.id ? null : l.id)}>
                        {open === l.id ? "Hide" : "Details"}
                      </Button>
                    )}
                  </Td>
                </tr>,
              ];
              if (open === l.id)
                rows.push(
                  <tr key={`${l.id}-d`}>
                    <td colSpan={5} className="bg-panel-2 px-4 py-3">
                      <JsonView value={l.metadata} />
                    </td>
                  </tr>,
                );
              return rows;
            })}
          </SettingsTable>
          <div className="flex items-center justify-between border-t border-line px-4 py-2 text-xs text-subtle">
            <span>{logs.data!.total.toLocaleString()} events</span>
            <div className="flex items-center gap-2">
              <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                Previous
              </Button>
              <span>
                {page} / {pages}
              </span>
              <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => setPage(page + 1)}>
                Next
              </Button>
            </div>
          </div>
        </>
      )}
    </Section>
  );
}
