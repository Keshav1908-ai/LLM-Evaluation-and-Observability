import { z } from "zod";

/** Mirrors the backend password policy so users see problems before submitting. */
export const passwordSchema = z
  .string()
  .min(10, "Use at least 10 characters")
  .max(200, "Use at most 200 characters")
  .refine(
    (v) => [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(v)).length >= 3,
    "Mix at least three of: lowercase, uppercase, digits, symbols",
  );

export const emailSchema = z.string().trim().min(1, "Enter your email").email("Enter a valid email address");

export const loginSchema = z.object({ email: emailSchema, password: z.string().min(1, "Enter your password") });

export const registerSchema = z
  .object({
    full_name: z.string().trim().max(120).optional(),
    email: emailSchema,
    password: passwordSchema,
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords don't match" });

export const resetSchema = z
  .object({ token: z.string().min(10, "Paste the reset token"), password: passwordSchema, confirm: z.string() })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords don't match" });
