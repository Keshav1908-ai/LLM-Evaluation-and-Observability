"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2, UserPlus } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { toast } from "sonner";

import { ErrorState, LoadingRows, Mono, toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect, Textarea } from "@/components/ui/form";
import { Confirm, Dialog, DialogContent, DialogFooter } from "@/components/ui/overlays";
import { Badge } from "@/components/ui/primitives";
import { ApiError, del, get, patch, post } from "@/lib/api/client";
import type { Environment, Project, ProjectMember } from "@/lib/api/types";
import { ago } from "@/lib/format";
import { ENV_COLORS, cn, envColor } from "@/lib/utils";
import { useWorkspace } from "@/lib/workspace";

import { ReadOnlyNote, Section, SettingsTable, Td } from "./shared";

const PROJECT_ROLES = ["owner", "developer", "viewer"] as const;

export function ProjectSettingsPanel() {
  const { project, can } = useWorkspace();
  const manage = can("project:manage");
  return (
    <div className="space-y-4">
      <ProjectGeneral key={project.id} project={project} manage={manage} />
      <ProjectMembers project={project} manage={can("members:manage")} />
      {manage && <DangerZone project={project} />}
      <NewProjectDialog />
    </div>
  );
}

function ProjectGeneral({ project, manage }: { project: Project; manage: boolean }) {
  const qc = useQueryClient();
  const [name, setName] = React.useState(project.name);
  const [description, setDescription] = React.useState(project.description);
  const dirty = name.trim() !== project.name || description !== project.description;
  const save = useMutation({
    mutationFn: () => patch<Project>(`/projects/${project.id}`, { name: name.trim(), description }),
    onSuccess: () => {
      toast.success("Project saved");
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (e) => toastError(e),
  });
  return (
    <Section
      title="Project"
      description={
        <>
          {project.organization_name} · your role: {project.role ?? "organization admin"}
          {project.is_demo && " · contains synthetic demo data"}
        </>
      }
    >
      <form
        className="grid max-w-2xl gap-4 p-4"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <div className="grid gap-4 sm:grid-cols-[1fr_14rem]">
          <Field label="Name">
            <Input value={name} onChange={(e) => setName(e.target.value)} disabled={!manage} minLength={2} maxLength={120} />
          </Field>
          <Field label="Project ID" hint="Sent as X-Project-ID by API clients">
            <div className="flex items-center gap-1">
              <Input value={project.id} readOnly className="font-mono text-xs" />
            </div>
          </Field>
        </div>
        <Field label="Description">
          <Textarea value={description} onChange={(e) => setDescription(e.target.value)} disabled={!manage} rows={3} maxLength={2000} />
        </Field>
        {manage ? (
          <div>
            <Button type="submit" variant="primary" loading={save.isPending} disabled={!dirty || name.trim().length < 2}>
              Save project
            </Button>
          </div>
        ) : (
          <ReadOnlyNote>Only project owners can change these details.</ReadOnlyNote>
        )}
      </form>
    </Section>
  );
}

function ProjectMembers({ project, manage }: { project: Project; manage: boolean }) {
  const { me } = useWorkspace();
  const qc = useQueryClient();
  const key = ["project-members", project.id];
  const members = useQuery({ queryKey: key, queryFn: () => get<ProjectMember[]>(`/projects/${project.id}/members`) });
  const refresh = () => qc.invalidateQueries({ queryKey: key });
  const setRole = async (m: ProjectMember, role: string) => {
    try {
      await patch(`/projects/${project.id}/members/${m.user_id}`, { role });
      toast.success(`${m.email} is now ${role}`);
      refresh();
    } catch (e) {
      toastError(e, "Couldn't change role");
    }
  };
  return (
    <Section
      title="Project members"
      description="Owners manage everything; developers run prompts, evaluations and alerts; viewers are read-only. Organization admins have owner access to every project."
      actions={manage && <AddProjectMember project={project} onDone={refresh} />}
    >
      {members.isLoading ? (
        <LoadingRows rows={3} className="p-4" />
      ) : members.isError ? (
        <ErrorState error={members.error} onRetry={() => members.refetch()} className="m-4" />
      ) : (
        <SettingsTable head={["Member", "Role", "Access via", ""]}>
          {members.data!.map((m) => {
            const editable = manage && m.source === "project" && m.user_id !== me.user.id;
            return (
              <tr key={m.user_id}>
                <Td>
                  <div className="font-medium">
                    {m.full_name || m.email} {m.user_id === me.user.id && <Badge tone="outline">you</Badge>}
                  </div>
                  <div className="text-xs text-subtle">{m.email}</div>
                </Td>
                <Td>
                  {editable ? (
                    <NativeSelect aria-label={`Project role for ${m.email}`} value={m.role} onChange={(e) => setRole(m, e.target.value)} className="h-7 w-28 text-xs">
                      {PROJECT_ROLES.map((r) => (
                        <option key={r}>{r}</option>
                      ))}
                    </NativeSelect>
                  ) : (
                    <Badge tone={m.role === "viewer" ? "neutral" : "accent"}>{m.role}</Badge>
                  )}
                </Td>
                <Td className="text-xs text-muted">{m.source === "organization" ? "Organization admin" : "Project membership"}</Td>
                <Td>
                  {editable && (
                    <Confirm
                      trigger={
                        <Button variant="danger-ghost" size="icon-sm" aria-label={`Remove ${m.email} from project`}>
                          <Trash2 />
                        </Button>
                      }
                      title={`Remove ${m.email} from ${project.name}?`}
                      description="They keep their organization membership but lose access to this project."
                      confirmLabel="Remove"
                      onConfirm={async () => {
                        try {
                          await del(`/projects/${project.id}/members/${m.user_id}`);
                          toast.success("Removed from project");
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

function AddProjectMember({ project, onDone }: { project: Project; onDone: () => void }) {
  const [open, setOpen] = React.useState(false);
  const [email, setEmail] = React.useState("");
  const [role, setRole] = React.useState("developer");
  const [error, setError] = React.useState<string>();
  const add = useMutation({
    mutationFn: () => post(`/projects/${project.id}/members`, { email: email.trim(), role }),
    onSuccess: () => {
      toast.success(`${email.trim()} added to ${project.name}`);
      setOpen(false);
      setEmail("");
      onDone();
    },
    onError: (e) => (e instanceof ApiError && e.status < 500 ? setError(e.fieldErrors.email ?? e.message) : toastError(e)),
  });
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button variant="secondary" size="sm" onClick={() => setOpen(true)}>
        <UserPlus /> Add to project
      </Button>
      <DialogContent title={`Add someone to ${project.name}`} description="They must already belong to the organization. Invite new people from Organization settings.">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError(undefined);
            add.mutate();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-[1fr_9rem]">
            <Field label="Email" error={error}>
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus required />
            </Field>
            <Field label="Role">
              <NativeSelect value={role} onChange={(e) => setRole(e.target.value)}>
                {PROJECT_ROLES.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <DialogFooter>
            <Button type="button" variant="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={add.isPending} disabled={!email.trim()}>
              Add to project
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function DangerZone({ project }: { project: Project }) {
  const { projects, setProject } = useWorkspace();
  const qc = useQueryClient();
  const router = useRouter();
  const [typed, setTyped] = React.useState("");
  const other = projects.find((p) => p.id !== project.id);
  return (
    <Section title="Delete project" description="Removes every trace, prompt, dataset, evaluation, alert and API key in this project. This can't be undone." className="border-crit/40">
      <div className="flex flex-wrap items-end gap-3 p-4">
        <Field label={`Type "${project.name}" to confirm`} className="w-72">
          <Input value={typed} onChange={(e) => setTyped(e.target.value)} />
        </Field>
        <Confirm
          trigger={
            <Button variant="danger" disabled={typed !== project.name}>
              Delete project
            </Button>
          }
          title={`Delete ${project.name}?`}
          description={other ? `You'll be switched to ${other.name}.` : "This is your only project; you'll be asked to create a new one."}
          confirmLabel="Delete forever"
          onConfirm={async () => {
            try {
              await del(`/projects/${project.id}`);
              toast.success(`Deleted ${project.name}`);
              if (other) setProject(other.id);
              await qc.invalidateQueries({ queryKey: ["projects"] });
              await qc.invalidateQueries({ queryKey: ["organizations"] });
              router.push(other ? "/overview" : "/onboarding");
            } catch (e) {
              toastError(e);
            }
          }}
        />
      </div>
    </Section>
  );
}

/** Opened from the project switcher via /settings?tab=project&new=1. */
export function NewProjectDialog() {
  const { organizations, organization, setProject } = useWorkspace();
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const open = params.get("new") === "1";
  const adminOrgs = organizations.filter((o) => o.role === "owner" || o.role === "admin");
  const [orgId, setOrgId] = React.useState<string>("");
  const effectiveOrg = orgId || (adminOrgs.some((o) => o.id === organization?.id) ? organization!.id : adminOrgs[0]?.id) || "";
  const [name, setName] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [error, setError] = React.useState<string>();
  const close = () => {
    const sp = new URLSearchParams(params.toString());
    sp.delete("new");
    router.replace(`${pathname}?${sp.toString()}`);
  };
  const create = useMutation({
    mutationFn: () => post<Project>("/projects", { organization_id: effectiveOrg, name: name.trim(), description }, { project: false }),
    onSuccess: async (p) => {
      toast.success(`Created ${p.name}. It comes with production/staging/development environments and an offline mock provider.`);
      await qc.invalidateQueries({ queryKey: ["projects"] });
      await qc.invalidateQueries({ queryKey: ["organizations"] });
      setProject(p.id);
      setName("");
      setDescription("");
      router.push("/overview");
    },
    onError: (e) => (e instanceof ApiError && e.status < 500 ? setError(e.fieldErrors.name ?? e.message) : toastError(e)),
  });
  return (
    <Dialog open={open} onOpenChange={(o) => !o && close()}>
      <DialogContent title="New project" description="Projects isolate traces, prompts, datasets, evaluations and API keys.">
        {adminOrgs.length === 0 ? (
          <ReadOnlyNote>Only organization owners and admins can create projects. Ask an admin to create one for you.</ReadOnlyNote>
        ) : (
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              setError(undefined);
              create.mutate();
            }}
          >
            {adminOrgs.length > 1 && (
              <Field label="Organization">
                <NativeSelect value={effectiveOrg} onChange={(e) => setOrgId(e.target.value)}>
                  {adminOrgs.map((o) => (
                    <option key={o.id} value={o.id}>
                      {o.name}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
            )}
            <Field label="Name" error={error}>
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus minLength={2} maxLength={120} placeholder="Support assistant" />
            </Field>
            <Field label="Description" hint="Optional">
              <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={2} maxLength={2000} />
            </Field>
            <DialogFooter>
              <Button type="button" variant="secondary" onClick={close}>
                Cancel
              </Button>
              <Button type="submit" variant="primary" loading={create.isPending} disabled={name.trim().length < 2}>
                Create project
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

// ── Environments ────────────────────────────────────────────────────────────
export function EnvironmentSettings() {
  const { project, can } = useWorkspace();
  const qc = useQueryClient();
  const manage = can("project:manage");
  const key = ["environments", project.id];
  const envs = useQuery({ queryKey: key, queryFn: () => get<Environment[]>(`/projects/${project.id}/environments`) });
  const [name, setName] = React.useState("");
  const [color, setColor] = React.useState("violet");
  const [error, setError] = React.useState<string>();
  const valid = /^[a-zA-Z0-9_-]+$/.test(name);
  const create = useMutation({
    mutationFn: () => post<Environment>(`/projects/${project.id}/environments`, { name, color }),
    onSuccess: (e) => {
      toast.success(`Environment ${e.name} created`);
      setName("");
      qc.invalidateQueries({ queryKey: key });
    },
    onError: (e) => (e instanceof ApiError && e.status < 500 ? setError(e.fieldErrors.name ?? e.message) : toastError(e)),
  });
  return (
    <Section
      title="Environments"
      description={
        <>
          Traces are tagged with an environment by the SDK (<Mono>environment=&quot;production&quot;</Mono>). Ingest accepts any name; register it here to make it selectable in the environment switcher.
        </>
      }
    >
      {manage && (
        <form
          className="flex flex-wrap items-end gap-3 border-b border-line p-4"
          onSubmit={(e) => {
            e.preventDefault();
            setError(undefined);
            create.mutate();
          }}
        >
          <Field label="Name" error={error ?? (name && !valid ? "Letters, numbers, - and _ only" : undefined)} className="w-56">
            <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="canary" />
          </Field>
          <fieldset className="flex flex-col gap-1.5">
            <legend className="mb-1.5 text-xs font-medium text-muted">Color</legend>
            <div className="flex h-8 items-center gap-1.5">
              {Object.keys(ENV_COLORS).map((c) => (
                <button
                  key={c}
                  type="button"
                  aria-label={c}
                  aria-pressed={color === c}
                  onClick={() => setColor(c)}
                  className={cn("size-6 rounded-full border-2 border-transparent outline-offset-2", color === c && "border-fg")}
                  style={{ background: ENV_COLORS[c] }}
                />
              ))}
            </div>
          </fieldset>
          <Button type="submit" variant="primary" loading={create.isPending} disabled={!name || !valid}>
            <Plus /> Add environment
          </Button>
        </form>
      )}
      {envs.isLoading ? (
        <LoadingRows rows={3} className="p-4" />
      ) : envs.isError ? (
        <ErrorState error={envs.error} onRetry={() => envs.refetch()} className="m-4" />
      ) : (
        <SettingsTable head={["Environment", "Created", ""]} empty="No environments yet.">
          {envs.data!.map((e) => (
            <tr key={e.id}>
              <Td>
                <span className="inline-flex items-center gap-2">
                  <span className="size-2.5 rounded-full" style={{ background: envColor(e.color) }} aria-hidden />
                  <Mono>{e.name}</Mono>
                </span>
              </Td>
              <Td className="text-xs text-muted">{ago(e.created_at)}</Td>
              <Td>
                {manage && (
                  <Confirm
                    trigger={
                      <Button variant="danger-ghost" size="icon-sm" aria-label={`Delete ${e.name}`}>
                        <Trash2 />
                      </Button>
                    }
                    title={`Delete environment ${e.name}?`}
                    description="Existing traces keep their environment label; it just disappears from the environment switcher."
                    confirmLabel="Delete"
                    onConfirm={async () => {
                      try {
                        await del(`/projects/${project.id}/environments/${e.id}`);
                        toast.success("Environment deleted");
                        qc.invalidateQueries({ queryKey: key });
                      } catch (err) {
                        toastError(err);
                      }
                    }}
                  />
                )}
              </Td>
            </tr>
          ))}
        </SettingsTable>
      )}
    </Section>
  );
}
