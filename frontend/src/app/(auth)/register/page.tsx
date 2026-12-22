"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import * as React from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { ApiError, post } from "@/lib/api/client";
import { registerSchema } from "@/lib/validation";

export default function RegisterPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const [error, setError] = React.useState<string | null>(null);
  const form = useForm<z.infer<typeof registerSchema>>({
    resolver: zodResolver(registerSchema),
    defaultValues: { full_name: "", email: "", password: "", confirm: "" },
  });
  // Invitation emails link to /register?email=…; prefill it so the invite is matched on sign-up.
  React.useEffect(() => {
    const invited = new URLSearchParams(window.location.search).get("email");
    if (invited) form.setValue("email", invited);
  }, [form]);

  const onSubmit = form.handleSubmit(async ({ full_name, email, password }) => {
    const values = { full_name, email, password };
    setError(null);
    try {
      await post("/auth/register", values, { project: false });
      qc.clear();
      router.replace("/onboarding");
    } catch (e) {
      if (e instanceof ApiError) {
        const fields = e.fieldErrors;
        if (fields.password) form.setError("password", { message: fields.password });
        if (fields.email) form.setError("email", { message: fields.email });
        setError(Object.keys(fields).length ? null : e.message);
      } else setError("Registration failed");
    }
  });

  return (
    <>
      <h1 className="text-xl font-semibold tracking-tight">Create your account</h1>
      <p className="mt-1 mb-6 text-sm text-muted">
        Already have one?{" "}
        <Link href="/login" className="text-accent hover:underline">
          Sign in
        </Link>
      </p>
      <form method="post" onSubmit={onSubmit} noValidate className="space-y-4">
        {error && (
          <p role="alert" className="rounded-md border border-crit/40 bg-crit-soft px-3 py-2 text-sm text-crit">
            {error}
          </p>
        )}
        <Field label="Name" error={form.formState.errors.full_name?.message}>
          <Input autoComplete="name" autoFocus {...form.register("full_name")} />
        </Field>
        <Field label="Work email" error={form.formState.errors.email?.message}>
          <Input type="email" autoComplete="email" {...form.register("email")} />
        </Field>
        <Field label="Password" hint="10+ characters, mixing at least three of: lowercase, uppercase, digits, symbols." error={form.formState.errors.password?.message}>
          <Input type="password" autoComplete="new-password" {...form.register("password")} />
        </Field>
        <Field label="Confirm password" error={form.formState.errors.confirm?.message}>
          <Input type="password" autoComplete="new-password" {...form.register("confirm")} />
        </Field>
        <Button type="submit" variant="primary" size="lg" className="w-full" loading={form.formState.isSubmitting}>
          Create account
        </Button>
      </form>
    </>
  );
}
