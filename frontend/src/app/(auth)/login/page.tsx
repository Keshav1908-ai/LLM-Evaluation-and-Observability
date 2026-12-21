"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { useForm } from "react-hook-form";
import type { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { ApiError, post } from "@/lib/api/client";
import { loginSchema } from "@/lib/validation";

function safeNext(next: string | null): string {
  // Only same-site relative paths: never redirect off-site after sign-in.
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const [error, setError] = React.useState<string | null>(null);
  const form = useForm<z.infer<typeof loginSchema>>({ resolver: zodResolver(loginSchema), defaultValues: { email: "", password: "" } });

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      await post("/auth/login", values, { project: false });
      qc.clear();
      router.replace(safeNext(params.get("next")));
    } catch (e) {
      setError(e instanceof ApiError ? (e.status === 429 ? "Too many attempts. Wait a minute and try again." : e.message) : "Sign-in failed");
    }
  });

  return (
    <form method="post" onSubmit={onSubmit} noValidate className="space-y-4">
      {error && (
        <p role="alert" className="rounded-md border border-crit/40 bg-crit-soft px-3 py-2 text-sm text-crit">
          {error}
        </p>
      )}
      <Field label="Email" error={form.formState.errors.email?.message}>
        <Input type="email" autoComplete="email" autoFocus {...form.register("email")} />
      </Field>
      <Field
        label={
          <span className="flex w-full justify-between">
            Password
            <Link href="/forgot-password" className="font-normal text-accent hover:underline">
              Forgot password?
            </Link>
          </span>
        }
        error={form.formState.errors.password?.message}
      >
        <Input type="password" autoComplete="current-password" {...form.register("password")} />
      </Field>
      <Button type="submit" variant="primary" className="w-full" size="lg" loading={form.formState.isSubmitting}>
        Sign in
      </Button>
    </form>
  );
}

export default function LoginPage() {
  return (
    <>
      <h1 className="text-xl font-semibold tracking-tight">Sign in to LLMInsight</h1>
      <p className="mt-1 mb-6 text-sm text-muted">
        New here?{" "}
        <Link href="/register" className="text-accent hover:underline">
          Create an account
        </Link>
      </p>
      <React.Suspense>
        <LoginForm />
      </React.Suspense>
      <div className="mt-8 rounded-lg border border-line bg-panel px-4 py-3 text-xs text-muted">
        <p className="font-medium text-fg">Exploring locally?</p>
        <p className="mt-1">
          After <code className="font-mono">python -m app.seed</code>, sign in as <span className="font-mono text-fg">demo@llminsight.dev</span> with{" "}
          <span className="font-mono text-fg">Demo-Password-2026!</span> to browse synthetic demo data.
        </p>
      </div>
    </>
  );
}
