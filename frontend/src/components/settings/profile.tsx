"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTheme } from "next-themes";
import * as React from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { toastError } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, NativeSelect } from "@/components/ui/form";
import { ApiError, patch, post } from "@/lib/api/client";
import { passwordSchema } from "@/lib/validation";
import { useWorkspace } from "@/lib/workspace";

import { Section } from "./shared";

export function ProfileSettings() {
  const { me, projects } = useWorkspace();
  const qc = useQueryClient();
  const { theme, setTheme } = useTheme();
  const prefs = me.user.preferences as { default_project_id?: string; theme?: string };
  const [name, setName] = React.useState(me.user.full_name);
  const [defaultProject, setDefaultProject] = React.useState(prefs.default_project_id ?? "");

  const save = useMutation({
    mutationFn: () => patch("/auth/me", { full_name: name.trim(), preferences: { default_project_id: defaultProject || null, theme: (theme as "dark" | "light" | "system") ?? null } }, { project: false }),
    onSuccess: () => {
      toast.success("Profile saved");
      qc.invalidateQueries({ queryKey: ["me"] });
    },
    onError: (e) => toastError(e),
  });

  return (
    <div className="space-y-4">
      <Section title="Profile" description="How you appear to teammates in notes, audit logs and run history.">
        <form
          className="grid max-w-xl gap-4 p-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label="Email" hint="Email changes aren't supported yet.">
            <Input value={me.user.email} disabled />
          </Field>
          <Field label="Full name">
            <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={200} autoComplete="name" />
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Theme">
              <NativeSelect value={theme ?? "dark"} onChange={(e) => setTheme(e.target.value)}>
                <option value="dark">Dark</option>
                <option value="light">Light</option>
                <option value="system">Match system</option>
              </NativeSelect>
            </Field>
            <Field label="Default project" hint="Opened after sign-in">
              <NativeSelect value={defaultProject} onChange={(e) => setDefaultProject(e.target.value)}>
                <option value="">Last used</option>
                {projects.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.organization_name} / {p.name}
                  </option>
                ))}
              </NativeSelect>
            </Field>
          </div>
          <div>
            <Button type="submit" variant="primary" loading={save.isPending}>
              Save profile
            </Button>
          </div>
        </form>
      </Section>
      <ChangePassword />
    </div>
  );
}

const changeSchema = z
  .object({ current_password: z.string().min(1, "Enter your current password"), new_password: passwordSchema, confirm: z.string() })
  .refine((v) => v.new_password === v.confirm, { path: ["confirm"], message: "Passwords don't match" });

function ChangePassword() {
  const form = useForm<z.infer<typeof changeSchema>>({ resolver: zodResolver(changeSchema), defaultValues: { current_password: "", new_password: "", confirm: "" } });
  const submit = form.handleSubmit(async ({ current_password, new_password }) => {
    try {
      await post("/auth/change-password", { current_password, new_password }, { project: false });
      toast.success("Password changed. Other sessions were signed out.");
      form.reset();
    } catch (e) {
      if (e instanceof ApiError && e.fieldErrors.current_password) form.setError("current_password", { message: e.fieldErrors.current_password });
      else if (e instanceof ApiError && e.fieldErrors.new_password) form.setError("new_password", { message: e.fieldErrors.new_password });
      else toastError(e);
    }
  });
  const err = form.formState.errors;
  return (
    <Section title="Password" description="At least 10 characters, using three of: lowercase, uppercase, digits, symbols.">
      <form className="grid max-w-xl gap-4 p-4" onSubmit={submit} method="post" noValidate>
        <Field label="Current password" error={err.current_password?.message}>
          <Input type="password" autoComplete="current-password" {...form.register("current_password")} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="New password" error={err.new_password?.message}>
            <Input type="password" autoComplete="new-password" {...form.register("new_password")} />
          </Field>
          <Field label="Confirm new password" error={err.confirm?.message}>
            <Input type="password" autoComplete="new-password" {...form.register("confirm")} />
          </Field>
        </div>
        <div>
          <Button type="submit" variant="secondary" loading={form.formState.isSubmitting}>
            Change password
          </Button>
        </div>
      </form>
    </Section>
  );
}
