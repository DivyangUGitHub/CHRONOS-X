import { expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const creds: Record<string, { password: string }> = JSON.parse(
  readFileSync(
    resolve(
      process.env.CHRONOS_DATA_DIR ?? resolve(import.meta.dirname, "../../../data"),
      "demo_credentials.json",
    ),
    "utf8",
  ),
);

export const passwordOf = (email: string) => creds[email].password;

export async function signIn(page: Page, email = "analyst@northwind.demo") {
  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(passwordOf(email));
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("navigation", { name: "Workflow" })).toBeVisible();
}

/** Import the synthetic sample once per workspace. */
export async function ensureData(page: Page) {
  const empty = page.getByText("No data imported yet.");
  const issues = page.getByRole("heading", { name: "Data issues" });
  await expect(empty.or(issues)).toBeVisible();
  if (await empty.isVisible()) await page.getByRole("button", { name: "Import seeded sample" }).click();
  await expect(issues).toBeVisible({ timeout: 60_000 });
}
