import { expect, type Page } from "@playwright/test";

export const DEMO = { email: "demo@llminsight.dev", password: "Demo-Password-2026!" };
export const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8000";

export async function login(page: Page, email = DEMO.email, password = DEMO.password) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/overview/);
}

/** Registers a brand-new user and workspace through the UI; returns the credentials. */
export async function registerFreshUser(page: Page) {
  const email = `e2e-${Date.now()}-${Math.floor(Math.random() * 1e6)}@example.com`;
  const password = "E2e-Password-123";
  await page.goto("/register");
  await page.getByLabel("Name").fill("E2E User");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password").fill(password);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page).toHaveURL(/\/onboarding/);
  await page.getByLabel("Organization").fill("E2E Org");
  await page.getByLabel("First project").fill("E2E Project");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/overview/);
  return { email, password };
}
