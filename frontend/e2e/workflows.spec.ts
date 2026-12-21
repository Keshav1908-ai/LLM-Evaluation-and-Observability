import { expect, test } from "@playwright/test";

import { login } from "./helpers";

// These run against the seeded demo workspace (python -m app.seed). Evaluations use the offline mock provider.

test.beforeEach(async ({ page }) => {
  await login(page);
});

test("prompt playground runs a prompt on the mock provider and records a trace", async ({ page }) => {
  await page.goto("/prompts");
  await page.getByText("support-answer", { exact: true }).first().click();
  await expect(page).toHaveURL(/\/prompts\/[0-9a-f-]{36}/);
  await page.getByRole("tab", { name: "Playground" }).click();
  const boxes = page.locator("textarea");
  for (let i = 0; i < (await boxes.count()); i++) await boxes.nth(i).fill(i === 0 ? "Reset links expire after 30 minutes." : "How do I reset my password?");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByRole("link", { name: /trace/i }).first()).toBeVisible({ timeout: 30_000 });
});

test("evaluation wizard starts a run that completes with a scorecard", async ({ page }) => {
  await page.goto("/evaluations/new");
  await expect(page.getByText("Token F1").first()).toBeVisible();
  await page.locator("label", { hasText: "Token F1" }).first().locator('button[role="checkbox"]').click();
  await page.getByLabel("Run name").fill(`e2e wizard ${Date.now()}`);
  await page.getByRole("button", { name: "Start evaluation" }).click();
  await expect(page).toHaveURL(/\/evaluations\/[0-9a-f-]{36}/);
  await expect(page.getByText("Scorecard")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/simulated/i).first()).toBeVisible();
});

test("analytics and alerts render from real data", async ({ page }) => {
  await page.goto("/analytics?tab=latency");
  await expect(page.getByText(/p95/i).first()).toBeVisible();
  await page.goto("/alerts?tab=rules");
  await expect(page.getByRole("button", { name: /new rule|create rule/i }).first()).toBeVisible();
});
