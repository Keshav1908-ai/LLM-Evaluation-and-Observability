"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import * as React from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { CopyButton } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { ApiError, post } from "@/lib/api/client";
import { emailSchema } from "@/lib/validation";

const schema = z.object({ email: emailSchema });

export default function ForgotPasswordPage() {
  const [result, setResult] = React.useState<{ message: string; dev_reset_token?: string | null } | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const form = useForm<z.infer<typeof schema>>({ resolver: zodResolver(schema), defaultValues: { email: "" } });

  const onSubmit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      setResult(await post("/auth/forgot-password", values, { project: false }));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Request failed");
    }
  });

  return (
    <>
      <h1 className="text-xl font-semibold tracking-tight">Reset your password</h1>
      <p className="mt-1 mb-6 text-sm text-muted">Enter your account email and we&apos;ll send you a single-use reset link.</p>
      {result ? (
        <div className="space-y-4">
          <p className="rounded-md border border-line bg-panel px-3 py-2 text-sm">{result.message}</p>
          {result.dev_reset_token && (
            <div className="rounded-md border border-warn/40 bg-warn-soft px-3 py-2 text-xs">
              <p className="font-medium text-fg">Development mode: no mail server is configured</p>
              <p className="mt-1 text-muted">The API returned the token directly (EXPOSE_RESET_TOKENS=true). Disable this in production.</p>
              <div className="mt-2 flex items-center gap-1 rounded bg-panel px-2 py-1">
                <code className="flex-1 truncate font-mono">{result.dev_reset_token}</code>
                <CopyButton value={result.dev_reset_token} label="Copy token" />
              </div>
              <Link href={`/reset-password?token=${encodeURIComponent(result.dev_reset_token)}`} className="mt-2 inline-block text-accent hover:underline">
                Continue to set a new password
              </Link>
            </div>
          )}
        </div>
      ) : (
        <form method="post" onSubmit={onSubmit} noValidate className="space-y-4">
          {error && (
            <p role="alert" className="rounded-md bg-crit-soft px-3 py-2 text-sm text-crit">
              {error}
            </p>
          )}
          <Field label="Email" error={form.formState.errors.email?.message}>
            <Input type="email" autoComplete="email" autoFocus {...form.register("email")} />
          </Field>
          <Button type="submit" variant="primary" size="lg" className="w-full" loading={form.formState.isSubmitting}>
            Send reset link
          </Button>
        </form>
      )}
      <p className="mt-6 text-sm">
        <Link href="/login" className="text-accent hover:underline">
          Back to sign in
        </Link>
      </p>
    </>
  );
}
