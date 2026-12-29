import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

// Captures real screenshots of the running app for docs/screenshots (not an assertion suite).
test.skip(!process.env.CHRONOS_SCREENSHOTS, "set CHRONOS_SCREENSHOTS=1 to capture");

for (const theme of ["light", "dark"] as const) {
  test(`capture ${theme}`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
    await page.addInitScript((t) => localStorage.setItem("chronos-theme", t), theme);
    const dir = `../../docs/screenshots/${info.project.name}-${theme}`;
    await page.goto("/");
    await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
    if (process.env.CHRONOS_GPU) await expect(page.locator(".orrery canvas")).toBeVisible();
    await page.screenshot({ path: `${dir}-sign-in.png` });
    await signIn(page);
    for (const [path, name, ready] of [
      ["/", "data", "Data issues"],
      ["/series", "series", "Calendar"],
      ["/backtests", "backtests", "Leaderboard"],
      ["/experiments", "experiments", "Validity checks"],
      ["/drift", "drift", "State history"],
      ["/registry", "registry", "Versions"],
      ["/forecast", "forecast", "Backtest leaderboard"],
      ["/decide", "decision", "Expected loss by quantity"],
    ]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { name: ready })).toBeVisible();
      await page.waitForLoadState("networkidle");
      // The worker names itself after the computer; published pictures must not.
      await page
        .locator(".log li")
        .evaluateAll((items) =>
          items.forEach(
            (li) => (li.textContent = li.textContent!.replace(/started by \S+/, "started by worker")),
          ),
        );
      // One tall picture has no viewport: stretch the background over it and put the phone menu at its end.
      await page.addStyleTag({
        content:
          "body{position:relative}body::before{position:absolute}@media(max-width:860px){.nav{position:absolute}}",
      });
      await page.screenshot({ path: `${dir}-${name}.png`, fullPage: true, timeout: 60_000 });
    }
  });
}
