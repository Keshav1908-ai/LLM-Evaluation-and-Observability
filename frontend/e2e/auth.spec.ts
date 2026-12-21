import { expect, test } from "@playwright/test";

import { DEMO, login, registerFreshUser } from "./helpers";

test("unauthenticated visitors are sent to login with a return path", async ({ page }) => {
  await page.goto("/traces");
  await expect(page).toHaveURL(/\/login\?next=%2Ftraces/);
});

test("wrong password shows an error and does not sign in", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill(DEMO.email);
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Invalid email or password")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
});

test("register, create a workspace, sign out and back in", async ({ page }) => {
  const { email, password } = await registerFreshUser(page);
  // A brand-new project has no traces: the overview must show an empty state, not invented numbers.
  await expect(page.getByText("No failed traces in this window")).toBeVisible();
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: /sign out/i }).click();
  await expect(page).toHaveURL(/\/login/);
  await login(page, email, password);
});
