import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

const PAGES = [
  ["Data & quality", "Data & quality"],
  ["Series explorer", "Series explorer"],
  ["Forecast studio", "Forecast studio"],
  ["Backtests", "Backtests"],
  ["Decision lab", "Decision lab"],
  ["Experiments", "Experiments"],
  ["Drift", "Drift"],
  ["Model registry", "Model registry"],
  ["Run history", "Run history"],
  ["Audit trail", "Audit trail"],
  ["Settings", "Settings"],
];

for (const theme of ["light", "dark"] as const) {
  test(`no WCAG A/AA violations on every page (${theme})`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    await page.goto("/");
    await page.evaluate((t) => localStorage.setItem("chronos-theme", t), theme);
    const scan = async (where: string) => {
      const r = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(r.violations.map((v) => `${where}: ${v.id} (${v.nodes.length})`)).toEqual([]);
    };
    await page.reload();
    await scan("login");
    await signIn(page, "reviewer@northwind.demo"); // this role reaches every page
    for (const [link, heading] of PAGES) {
      await page
        .getByRole("navigation", { name: "Workflow" })
        .getByRole("link", { name: new RegExp(link) })
        .click();
      await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
      await page.waitForLoadState("networkidle");
      await scan(link);
    }
  });
}

test("keyboard: skip link and workflow navigation", async ({ page }, info) => {
  test.skip(info.project.name !== "a11y", "keyboard journey on desktop");
  await signIn(page);
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();
});

test("no horizontal page overflow at 320px", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 720 });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth),
  ).toBeLessThanOrEqual(0);
  await signIn(page, "admin@northwind.demo");
  for (const path of [
    "/",
    "/series",
    "/forecast",
    "/backtests",
    "/decide",
    "/experiments",
    "/drift",
    "/registry",
    "/runs",
    "/audit",
    "/settings",
  ]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow, path).toBeLessThanOrEqual(0);
  }
});

test("motion on the sign-in page can be paused, and stays still with reduced motion", async ({ page }) => {
  const state = () =>
    page
      .locator(".marquee > div")
      .evaluateAll((lines) => lines.flatMap((el) => el.getAnimations().map((a) => a.playState)));
  const drawn = !!process.env.CHRONOS_GPU; // without a graphics card the page shows a still CSS sky
  const modelMoves = async () => {
    const model = page.locator(".orrery canvas");
    const before = await model.screenshot();
    await page.waitForTimeout(400);
    return !before.equals(await model.screenshot());
  };
  await page.goto("/");
  if (!drawn) await expect(page.locator(".orrery canvas")).toHaveCount(0);
  if (drawn) await expect.poll(modelMoves).toBe(true);
  await page.getByRole("button", { name: "Pause motion" }).click();
  await expect.poll(state).toEqual(["paused", "paused"]);
  if (drawn) await expect.poll(modelMoves).toBe(false);
  await page.getByRole("button", { name: "Resume motion" }).click();
  await expect.poll(state).toEqual(["running", "running"]);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(state).toEqual([]);
  if (drawn) await expect.poll(modelMoves).toBe(false);
});
