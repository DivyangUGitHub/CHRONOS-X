import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";
import { ensureData, passwordOf, signIn } from "./helpers";

test.skip(({ isMobile }) => isMobile, "these journeys change state; run them once");

const open = (page: Page, name: RegExp) =>
  page.getByRole("navigation", { name: "Workflow" }).getByRole("link", { name }).click();

test("explore a series as it was known earlier", async ({ page }) => {
  await signIn(page);
  await ensureData(page);
  await open(page, /Series explorer/);
  await expect(page.getByRole("img", { name: /Daily demand from/ })).toBeVisible();
  await expect(page.getByRole("img", { name: /Demand calendar/ })).toBeVisible();
  await expect(page.getByRole("cell", { name: "KPSS" })).toBeVisible();
  const days = page.locator(".figure", { hasText: "Days" }).locator(".value");
  const now = Number((await days.innerText()).replace(",", ""));
  await page.getByLabel("Known on the evening of").fill("2025-09-01");
  await expect(days).not.toHaveText(String(now));
  await expect(page).toHaveURL(/as_of=2025-09-01/);
});

test("backtest leaderboard drills down to raw errors", async ({ page }) => {
  await signIn(page);
  await ensureData(page);
  await open(page, /Backtests/);
  const form = page.getByRole("form", { name: "New backtest" });
  await expect(form.getByLabel("Trailing mean")).toBeVisible(); // the list arrives after the form
  for (const box of await form.getByRole("group", { name: "Models" }).getByRole("checkbox").all())
    if (await box.isChecked()) await box.uncheck();
  await form.getByLabel("Weekly seasonal naive (baseline)").check();
  await form.getByLabel("Trailing mean").check();
  await form.getByLabel("Weekly origins").selectOption("2");
  await form.getByRole("button", { name: "Freeze snapshot & compare" }).click();
  await expect(page.getByRole("region", { name: "Backtest leaderboard" })).toBeVisible({ timeout: 90_000 });
  await page.getByRole("button", { name: "Errors of Trailing mean", exact: true }).click();
  await expect(page.getByRole("heading", { name: /Raw errors: Trailing mean/ })).toBeVisible();
  await expect(page.getByText(/Show \d+ scored days/)).toBeVisible();
});

test("a broken experiment is held and a clean one is judged", async ({ page }) => {
  await signIn(page);
  await open(page, /Experiments/);
  await page.getByLabel("Inject broken assignment").check();
  await page.getByRole("button", { name: "Register & simulate" }).click();
  await expect(page.getByText("Held: a validity check failed")).toBeVisible({ timeout: 60_000 });
  await page.getByLabel("Inject broken assignment").uncheck();
  await page.getByRole("button", { name: "Register & simulate" }).click();
  await expect(page.getByText(/Treatment lowers simulated loss|Inconclusive|Keep control/)).toBeVisible({
    timeout: 60_000,
  });
});

test("a challenger is judged by its evidence and only a reviewer can approve it", async ({ browser }) => {
  const eng = await (await browser.newContext()).newPage();
  await signIn(eng, "engineer@northwind.demo");
  await open(eng, /Drift/);
  await eng
    .locator("label", { hasText: /^Model/ })
    .getByRole("combobox")
    .selectOption("lightgbm");
  await eng.getByRole("button", { name: "Train and shadow" }).click();
  await expect(eng.getByText("succeeded")).toBeVisible({ timeout: 180_000 });
  await open(eng, /Model registry/);
  await expect(eng.getByRole("region", { name: "Shadow comparison" })).toBeVisible();
  const propose = eng.getByRole("button", { name: "Propose for review" });
  if (!(await propose.isVisible())) {
    // Real evidence may hold or reject it; the page must then say why.
    await expect(eng.getByText(/^(Held|Rejected by the rules)$/)).toBeVisible();
    return;
  }
  await propose.click();
  await expect(eng.getByText("Needs the reviewer role")).toBeVisible();

  const rev = await (await browser.newContext()).newPage();
  await signIn(rev, "reviewer@northwind.demo");
  await open(rev, /Model registry/);
  await rev.getByLabel("Reason for the record").fill("Shadow evidence checked");
  await rev.getByRole("button", { name: "Approve this artifact" }).click();
  await expect(rev.getByText("Promoted. New forecasts can use this champion.")).toBeVisible({
    timeout: 60_000,
  });

  await open(eng, /Drift/);
  await eng.reload();
  await eng.getByRole("button", { name: "Run monitoring" }).click();
  await expect(eng.getByRole("heading", { name: "Forecast loss as labels matured" })).toBeVisible({
    timeout: 120_000,
  });
});

test("revoking export blocks the next download, and the audit trail shows it", async ({ browser }) => {
  const analyst = await (await browser.newContext()).newPage();
  await signIn(analyst, "analyst@harbor.demo");
  await ensureData(analyst);
  await expect(analyst.getByText("Quarantined").first()).toBeVisible();
  await open(analyst, /Forecast studio/);
  await analyst.getByLabel("Backtest origins").selectOption("2");
  await analyst.getByRole("button", { name: "Freeze snapshot & run" }).click();
  const save = analyst.getByRole("button", { name: "Export forecast CSV" });
  await expect(save).toBeVisible({ timeout: 180_000 });
  const first = analyst.waitForEvent("download");
  await save.click();
  await first;

  const admin = await (await browser.newContext()).newPage();
  await signIn(admin, "admin@harbor.demo");
  await open(admin, /Settings/);
  const box = admin
    .getByRole("group", { name: "Permissions of analyst@harbor.demo" })
    .getByRole("checkbox", { name: "export" });
  await box.click();
  await expect(box).not.toBeChecked();
  await save.click();
  await expect(analyst.getByRole("alert")).toBeVisible();
  await open(admin, /Audit trail/);
  await expect(admin.getByRole("cell", { name: "member_change" }).first()).toBeVisible();
});

test("an old sign-in must be confirmed before access changes", async ({ page }) => {
  await signIn(page, "admin@northwind.demo");
  await open(page, /Settings/);
  // Only the age of the sign-in is simulated; the confirmation and the retry reach the server.
  await page.route(
    "**/api/v1/members/*",
    (route) =>
      route.fulfill({
        status: 403,
        json: { error: { code: "step_up_required", message: "confirm", field_errors: {}, retryable: false } },
      }),
    { times: 1 },
  );
  const box = page
    .getByRole("group", { name: "Permissions of viewer@northwind.demo" })
    .getByRole("checkbox")
    .first();
  const before = await box.isChecked();
  await box.click();
  const dialog = page.getByRole("dialog", { name: "Confirm it is you" });
  await expect(dialog.getByLabel("Password")).toBeFocused();
  expect((await new AxeBuilder({ page }).include("dialog").analyze()).violations).toEqual([]);
  await dialog.getByLabel("Password").fill("not the password");
  await dialog.getByRole("button", { name: "Continue" }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await dialog.getByLabel("Password").fill(passwordOf("admin@northwind.demo"));
  await page.keyboard.press("Enter");
  await expect(dialog).toBeHidden();
  await expect(box).toBeChecked({ checked: !before });
  await box.click();
  await expect(box).toBeChecked({ checked: before });
});

test("a file with other column names is mapped before it is stored", async ({ page }) => {
  await signIn(page, "analyst@northwind.demo");
  const id = `map-${Date.now()}`;
  const head = "event_id,Hotel,period,event_at,available_at,revision,target,unit,censored,source,note";
  const row = `${id},${id},2025-04-01,2025-04-01T10:30:00Z,2025-04-02T06:00:00Z,1,5,portions,false,e2e,x`;
  await page.getByLabel("Or upload demand events (CSV, Parquet)").setInputFiles({
    name: "theirs.csv",
    mimeType: "text/csv",
    buffer: Buffer.from(`${head}\n${row}\n`),
  });
  const save = page.getByRole("button", { name: "Import with these columns" });
  await expect(save).toBeDisabled();
  await expect(page.getByText("Still to choose: series_id")).toBeVisible();
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(violations).toEqual([]);
  await page.getByLabel("Column for series_id").selectOption("Hotel");
  await expect(page.getByText("Not imported: note")).toBeVisible();
  await page.getByLabel("Column for available_at").selectOption("Not in my file");
  await expect(page.getByText("06:00 UTC on the next day (an assumption)")).toBeVisible();
  await save.click();
  await expect(save).toBeHidden();
  await expect(page.getByRole("link", { name: id })).toBeVisible();
});

test("a run that finishes meanwhile does not replace the one being decided on", async ({ page }) => {
  let calls = 0;
  await page.route(/\/runs\?limit=20&kind=forecast$/, async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const state = calls++ ? "SUCCEEDED" : "RUNNING";
    body.items.unshift({ ...body.items[0], id: "00000000-0000-4000-8000-000000000000", state });
    await route.fulfill({ response, json: body });
  });
  await signIn(page, "analyst@northwind.demo");
  await page.goto("/decide");
  await page.getByLabel("Shared capacity").fill("300");
  await expect.poll(() => calls).toBeGreaterThan(1);
  await page.waitForTimeout(500);
  await expect(page.getByLabel("Shared capacity")).toHaveValue("300");
});
