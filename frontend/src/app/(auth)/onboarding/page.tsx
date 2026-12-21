"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import * as React from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { ApiError, get, post, setApiProject } from "@/lib/api/client";
import type { Me, Organization, Project } from "@/lib/api/types";

const schema = z.object({
  organization: z.string().trim().min(2, "Name your organization").max(120),
  project: z.string().trim().min(2, "Name your first project").max(120),
});

export default function OnboardingPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const me = useQuery({ queryKey: ["me"], queryFn: () => get<Me>("/auth/me", undefined, { project: false }), retry: false });
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => get<Project[]>("/projects", undefined, { project: false }), enabled: me.isSuccess });
  const [error, setError] = React.useState<string | null>(null);
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema), defaultValues: { organization: "", project: "" } });

  React.useEffect(() => {
    if (me.isError) router.replace("/login?next=/onboarding");
  }, [me.isError, router]);
  React.useEffect(() => {
    if (projects.data?.length) router.replace("/overview");
  }, [projects.data, router]);

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      const org = await post<Organization>("/organizations", { name: values.organization, project_name: values.project }, { project: false });
      const list = await get<Project[]>("/projects", { organization_id: org.id }, { project: false });
      if (list[0]) setApiProject(list[0].id);
      await qc.invalidateQueries();
      router.replace("/overview");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't create the workspace");
    }
  });

  return (
    <>
      <h1 className="text-xl font-semibold tracking-tight">Set up your workspace</h1>
      <p className="mt-1 mb-6 text-sm text-muted">
        An organization holds your team; projects hold traces, prompts, datasets and evaluations. You&apos;ll get <span className="font-mono">development</span>,{" "}
        <span className="font-mono">staging</span> and <span className="font-mono">production</span> environments and an offline mock provider to start with.
      </p>
      <form method="post" onSubmit={onSubmit} noValidate className="space-y-4">
        {error && (
          <p role="alert" className="rounded-md bg-crit-soft px-3 py-2 text-sm text-crit">
            {error}
          </p>
        )}
        <Field label="Organization" error={form.formState.errors.organization?.message}>
          <Input autoFocus placeholder="Acme AI" {...form.register("organization")} />
        </Field>
        <Field label="First project" error={form.formState.errors.project?.message}>
          <Input placeholder="Support assistant" {...form.register("project")} />
        </Field>
        <Button type="submit" variant="primary" size="lg" className="w-full" loading={form.formState.isSubmitting}>
          Create workspace
        </Button>
      </form>
    </>
  );
}
