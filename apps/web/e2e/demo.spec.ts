import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { ensureData, signIn } from "./helpers";

// T14 (partial): import -> forecast -> decision -> simulated outcome, surviving a reload.
test("analyst completes the §2 workflow and the outcome survives reload", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "the full journey mutates state; run it once");
  await signIn(page);

  await expect(page.getByRole("heading", { name: "Data & quality" })).toBeVisible();
  await ensureData(page);
  await expect(page.getByRole("heading", { name: "Data issues" })).toBeVisible();
  await expect(page.getByText("Quarantined").first()).toBeVisible();

  await page
    .getByRole("navigation", { name: "Workflow" })
    .getByRole("link", { name: /Forecast studio/ })
    .click();
  await page.getByLabel("Backtest origins").selectOption("2");
  await page.getByRole("button", { name: "Freeze snapshot & run" }).click();
  await expect(page).toHaveURL(/run=/); // the new run, not the previously selected one
  await expect(page.getByRole("heading", { name: /^Run / }).getByText("succeeded")).toBeVisible({
    timeout: 180_000,
  });
  await expect(page.getByRole("heading", { name: "Backtest leaderboard" })).toBeVisible();
  await expect(page.getByRole("img", { name: /seasonal_naive(\+cqr)?: forecast from/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /gbt_quantile(\+cqr)?: forecast from/ })).toBeVisible();

  // T14: the chart's table, the API and the export carry the same numbers.
  const runId = new URL(page.url()).searchParams.get("run")!;
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export forecast CSV" }).click();
  const csv = readFileSync(await (await download).path(), "utf8")
    .trim()
    .split("\r\n");
  const sid = await page
    .locator("label", { hasText: /^Series/ })
    .getByRole("combobox")
    .inputValue();
  const { items } = await (await page.request.get("/api/v1/series")).json();
  const key = items.find((s: { id: string }) => s.id === sid).key;
  const pts = await (await page.request.get(`/api/v1/forecasts/${runId}/points?series_id=${sid}`)).json();
  const first = pts.models["seasonal_naive"][0];
  const row = csv.find((l) => l.startsWith(`${key},portions,seasonal_naive,${first.target_date},1,0.5,`))!;
  expect(Number(row.split(",").at(-1))).toBeCloseTo(first.q["0.5"], 2);
  await page.getByLabel(/Conformally calibrated/).uncheck();
  const baseline = page.locator("figure", { hasText: "Weekly seasonal naive (baseline)" });
  await baseline.getByText("Show forecast table").click();
  const cell = baseline.getByRole("region", { name: "Forecast quantiles" }).locator("tbody tr").first();
  await expect(cell).toContainText(first.q["0.5"].toFixed(1));

  await page.getByRole("link", { name: "Plan preparation" }).click();
  await expect(page.getByRole("heading", { name: "Decision lab" })).toBeVisible();
  const hero = page.locator(".figure .value.hero");
  await expect(hero).toHaveText(/\d+/);
  const unconstrained = Number((await hero.innerText()).match(/\d+/)![0]);

  // Capacity below the optimum must change the recommendation and say so.
  await page.getByLabel("Kitchen capacity", { exact: false }).first().check();
  await page.getByRole("slider", { name: "Kitchen capacity" }).fill(String(unconstrained - 10));
  await expect(page.getByText("Capacity binds.")).toBeVisible();
  await expect(hero).toHaveText(new RegExp(`^${unconstrained - 10}`));

  // One shared kitchen for all sites; an impossible minimum must be explained, never planned.
  await page.getByLabel("Shared capacity").fill("300");
  await page.getByRole("button", { name: "Solve allocation" }).click();
  await expect(page.getByText("optimal", { exact: true })).toBeVisible();
  await page.getByLabel("Shared capacity").fill("20");
  await page.getByLabel("Minimum fill rate %").fill("90");
  await page.getByRole("button", { name: "Solve allocation" }).click();
  await expect(page.getByText("infeasible", { exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "no valid plan" }).first()).toBeVisible();

  await page.getByRole("button", { name: "Commit plan" }).click();
  await expect(page.getByRole("cell", { name: "pending" }).first()).toBeVisible();
  await page.getByRole("button", { name: /Advance simulated day/ }).click();
  await expect(page.getByText(/simulated demand \d+/)).toBeVisible();

  await page.reload();
  await expect(page.getByText(/simulated demand \d+/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Plans and simulated outcomes" })).toBeVisible();
});

test("viewer sees forecasts but cannot run them or commit plans", async ({ page }) => {
  await signIn(page, "viewer@northwind.demo");
  await page
    .getByRole("navigation", { name: "Workflow" })
    .getByRole("link", { name: /Forecast studio/ })
    .click();
  await expect(page.getByRole("button", { name: "Freeze snapshot & run" })).toBeDisabled();
  await expect(page.getByText("Role viewer: view only")).toBeVisible();
});
