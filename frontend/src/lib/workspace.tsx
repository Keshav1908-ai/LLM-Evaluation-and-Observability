"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import * as React from "react";

import { useLocalStorage } from "@/lib/use-local-storage";
import { get, setApiProject, setUnauthorizedHandler, storedProjectId } from "@/lib/api/client";
import type { Environment, Me, Organization, Project } from "@/lib/api/types";

export const RANGES = [
  { value: "1h", label: "Last hour" },
  { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "90d", label: "Last 90 days" },
] as const;
export type RangeValue = (typeof RANGES)[number]["value"];

interface Workspace {
  me: Me;
  organizations: Organization[];
  projects: Project[];
  project: Project;
  organization: Organization | undefined;
  environments: Environment[];
  setProject: (id: string) => void;
  environment: string | null;
  setEnvironment: (env: string | null) => void;
  range: RangeValue;
  setRange: (r: RangeValue) => void;
  can: (permission: string) => boolean;
  /** Query params shared by every analytics/trace query on the page. */
  scope: { range: RangeValue; environment?: string };
}

const WorkspaceContext = React.createContext<Workspace | null>(null);

export function useWorkspace(): Workspace {
  const ctx = React.useContext(WorkspaceContext);
  if (!ctx) throw new Error("useWorkspace must be used inside <WorkspaceProvider>");
  return ctx;
}


/**
 * Loads the session, organizations and projects, then renders `children` with a selected project.
 * Unauthenticated visitors are sent to /login (with a return path); users without a project go to /onboarding.
 */
export function WorkspaceProvider({ children, fallback }: { children: React.ReactNode; fallback: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();

  React.useEffect(() => {
    setUnauthorizedHandler(() => {
      qc.clear();
      router.replace(`/login?next=${encodeURIComponent(window.location.pathname + window.location.search)}`);
    });
    return () => setUnauthorizedHandler(null);
  }, [qc, router]);

  const me = useQuery({ queryKey: ["me"], queryFn: () => get<Me>("/auth/me", undefined, { project: false }) });
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => get<Organization[]>("/organizations", undefined, { project: false }), enabled: me.isSuccess });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => get<Project[]>("/projects", undefined, { project: false }), enabled: me.isSuccess });

  const [picked, setPicked] = React.useState<string | null>(null);
  const [storedEnv, setStoredEnv] = useLocalStorage("llminsight.environment", "");
  const environment = storedEnv || null;
  const setEnvironment = React.useCallback((v: string | null) => setStoredEnv(v ?? ""), [setStoredEnv]);
  const [range, setRangeRaw] = useLocalStorage("llminsight.range", "7d");

  // Pick the project during render: explicit choice > remembered > user's default > first.
  const list = projects.data;
  const projectId = React.useMemo(() => {
    if (!list?.length || !me.data) return null;
    const prefs = me.data.user.preferences as { default_project_id?: string } | undefined;
    const candidates = [picked, storedProjectId(), prefs?.default_project_id];
    return candidates.find((id) => id && list.some((p) => p.id === id)) ?? list[0].id;
  }, [list, me.data, picked]);
  // The API client reads the project header from module state; keep it in step before children fetch.
  if (projectId) setApiProject(projectId);

  React.useEffect(() => {
    if (list && me.data && !list.length && pathname !== "/onboarding") router.replace("/onboarding");
  }, [list, me.data, pathname, router]);

  const project = list?.find((p) => p.id === projectId);
  const envs = useQuery({
    queryKey: ["environments", projectId],
    queryFn: () => get<Environment[]>(`/projects/${projectId}/environments`),
    enabled: Boolean(projectId),
  });

  const setProject = React.useCallback(
    (id: string) => {
      setApiProject(id);
      setPicked(id);
      setEnvironment(null);
      qc.removeQueries({ predicate: (q) => !["me", "organizations", "projects"].includes(q.queryKey[0] as string) });
    },
    [qc, setEnvironment],
  );

  const value = React.useMemo<Workspace | null>(() => {
    if (!me.data || !orgs.data || !project) return null;
    const perms = new Set(project.permissions);
    const r = (RANGES.some((x) => x.value === range) ? range : "7d") as RangeValue;
    return {
      me: me.data,
      organizations: orgs.data,
      projects: list ?? [],
      project,
      organization: orgs.data.find((o) => o.id === project.organization_id),
      environments: envs.data ?? [],
      setProject,
      environment,
      setEnvironment,
      range: r,
      setRange: (v) => setRangeRaw(v),
      can: (p) => perms.has(p),
      scope: { range: r, ...(environment ? { environment } : {}) },
    };
  }, [me.data, orgs.data, project, list, envs.data, setProject, environment, setEnvironment, range, setRangeRaw]);

  if (me.isError) return <>{fallback}</>;
  if (!value) return <>{fallback}</>;
  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>;
}

/** Query key helper: everything project-scoped is keyed by project so switching projects never mixes data. */
export function useProjectKey(...parts: unknown[]): unknown[] {
  const { project } = useWorkspace();
  return [parts[0], project.id, ...parts.slice(1)];
}
