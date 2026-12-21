"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import * as React from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import type { z } from "zod";

import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/form";
import { ApiError, post } from "@/lib/api/client";
import { resetSchema } from "@/lib/validation";

function ResetForm() {
  const params = useSearchParams();
  const router = useRouter();
  const [error, setError] = React.useState<string | null>(null);
  const form = useForm<z.infer<typeof resetSchema>>({
    resolver: zodResolver(resetSchema),
    defaultValues: { token: params.get("token") ?? "", password: "", confirm: "" },
  });
  const onSubmit = form.handleSubmit(async ({ token, password }) => {
    setError(null);
    try {
      await post("/auth/reset-password", { token, password }, { project: false });
      toast.success("Password updated. Sign in with your new password.");
      router.replace("/login");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Reset failed");
    }
  });
  return (
    <form method="post" onSubmit={onSubmit} noValidate className="space-y-4">
      {error && (
        <p role="alert" className="rounded-md bg-crit-soft px-3 py-2 text-sm text-crit">
          {error}
        </p>
      )}
      <Field label="Reset token" error={form.formState.errors.token?.message}>
        <Input className="font-mono" {...form.register("token")} />
      </Field>
      <Field label="New password" error={form.formState.errors.password?.message}>
        <Input type="password" autoComplete="new-password" {...form.register("password")} />
      </Field>
      <Field label="Confirm new password" error={form.formState.errors.confirm?.message}>
        <Input type="password" autoComplete="new-password" {...form.register("confirm")} />
      </Field>
      <Button type="submit" variant="primary" size="lg" className="w-full" loading={form.formState.isSubmitting}>
        Set new password
      </Button>
    </form>
  );
}

export default function ResetPasswordPage() {
  return (
    <>
      <h1 className="text-xl font-semibold tracking-tight">Choose a new password</h1>
      <p className="mt-1 mb-6 text-sm text-muted">Reset tokens expire after 30 minutes and work once. Every existing session is signed out.</p>
      <React.Suspense>
        <ResetForm />
      </React.Suspense>
      <p className="mt-6 text-sm">
        <Link href="/login" className="text-accent hover:underline">
          Back to sign in
        </Link>
      </p>
    </>
  );
}
