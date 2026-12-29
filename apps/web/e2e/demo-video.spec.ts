import { expect, type Page, test } from "@playwright/test";
import { passwordOf } from "./helpers";

// Records docs/demo from the running app (not an assertion suite). Run it after the desktop journeys, which leave a
// finished forecast, an experiment and an approved model behind. scripts/demo_video.sh then makes the MP4 and the GIF.
test.skip(!process.env.CHRONOS_VIDEO, "set CHRONOS_VIDEO=<file.webm> to record");
test.use({ viewport: { width: 1440, height: 900 }, trace: "off" }); // a trace would shrink the recorded frames

const CARD =
  "position:fixed;inset:0;display:grid;align-content:center;gap:28px;padding:0 110px;background:linear-gradient(150deg,#c9d6ff,#f6f1e8 45%,#ffd3ae);" +
  "color:#161a33;font:400 26px/1.45 'Open Sauce One',sans-serif";
const BIG = "font:400 92px/1 'Peace Sans',sans-serif";
const FORECAST = "color:#b8470c";

function recorder(page: Page) {
  let step = 0;
  const card = async (html: string, seconds: number) => {
    const shown = await page.screencast.showOverlay(`<div style="${CARD}">${html}</div>`);
    await page.waitForTimeout(seconds * 1000);
    return shown;
  };
  /** A numbered explanation along the bottom edge, held long enough to read while `act` happens above it. */
  const say = async (title: string, text: string, act?: () => Promise<unknown>) => {
    step += 1;
    const shown = await page.screencast.showOverlay(
      `<div style="position:fixed;left:0;right:0;bottom:0;display:flex;align-items:stretch;background:#f6f1e8;color:#161a33;
        border-top:3px solid #2f4bd6;font:400 21px/1.35 'Open Sauce One',sans-serif">
        <b style="display:grid;place-items:center;min-width:92px;background:#2f4bd6;color:#fff;font:400 34px 'Peace Sans'">${String(step).padStart(2, "0")}</b>
        <span style="padding:16px 28px"><b style="display:block;font:400 25px/1.35 'Peace Sans'">${title}</b>${text}</span></div>`,
    );
    const read = page.waitForTimeout(2200 + (title.length + text.length) * 42);
    await page.waitForTimeout(900);
    await act?.();
    await read;
    await shown.dispose();
  };
  return { card, say };
}

const scrollTo = (page: Page, selector: string) =>
  page
    .locator(selector)
    .first()
    .evaluate((el) =>
      window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - 96, behavior: "smooth" }),
    );
const open = async (page: Page, name: string) => {
  await page
    .getByRole("navigation", { name: "Workflow" })
    .getByRole("link", { name: new RegExp(name) })
    .click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await page.waitForLoadState("networkidle");
};

test("record the product tour", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  // The worker names itself after the computer; a published video must not. Runs before each paint.
  await page.addInitScript(() => {
    new MutationObserver(() => {
      for (const li of document.querySelectorAll(".log li")) {
        const w = document.createTreeWalker(li, NodeFilter.SHOW_TEXT);
        while (w.nextNode())
          if (/started by (?!worker$)\S+/.test(w.currentNode.nodeValue!))
            w.currentNode.nodeValue = w.currentNode.nodeValue!.replace(/started by \S+/, "started by worker");
      }
    }).observe(document, { childList: true, subtree: true, characterData: true });
  });
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  if (process.env.CHRONOS_GPU) await expect(page.locator(".orrery canvas")).toBeVisible();
  const { card, say } = recorder(page);
  await page.screencast.start({
    path: process.env.CHRONOS_VIDEO!,
    size: { width: 1440, height: 900 },
    quality: 95,
  });

  let shown = await card(
    `<div style="font:400 36px/1 'Peace Sans'">CHRONOS X</div>
     <div style="${BIG}">How many should we<br>prepare <span style="${FORECAST}">tomorrow?</span></div>
     <div>A tour of the running application. Every number on screen comes from synthetic data.</div>`,
    5,
  );
  await shown.dispose();
  await say(
    "The problem",
    "A hotel decides every evening how many breakfasts to prepare. Too few and guests go without. Too many and food is wasted.",
  );
  await say(
    "The idea",
    "At 20:00 the reports close. The forecast gives a range, and the cost of each mistake decides where in that range to land.",
    () => scrollTo(page, "#how"),
  );
  await say(
    "Three parts",
    "CHRONOS forecasts, ORACLE turns the range into a quantity, JANUS notices when the model has gone stale.",
    () => scrollTo(page, "#engines"),
  );

  const box = "background:#ffffffb0;border:1px solid #fff;border-radius:24px;padding:18px 20px;flex:1";
  shown = await card(
    `<div style="${BIG};font-size:64px">What happens to a report</div>
     <div style="display:flex;gap:14px;font-size:21px;line-height:1.35">
       <div style="${box}"><b>1. Store</b><br>PostgreSQL keeps every revision with the time it became visible.</div>
       <div style="${box}"><b>2. Freeze</b><br>A snapshot holds only what was known that evening.</div>
       <div style="${box}"><b>3. Forecast</b><br>A worker trains the models and tests them on past evenings.</div>
       <div style="${box}"><b>4. Decide</b><br>Costs and capacity pick the quantity.</div>
       <div style="${box}"><b>5. Watch</b><br>Real outcomes are compared with the forecast.</div></div>
     <div style="color:#3d4364">React and TypeScript in front, FastAPI and Python behind, a separate worker for training.</div>`,
    9,
  );
  await page.evaluate(() => window.scrollTo(0, 0));
  await shown.dispose();

  await say(
    "Sign in",
    "Six roles share a workspace. The server checks the role on every request. Here we are the analyst.",
    async () => {
      await page
        .getByLabel("Password")
        .pressSequentially(passwordOf("analyst@northwind.demo"), { delay: 45 });
      await page.getByRole("button", { name: "Sign in" }).click();
      await expect(page.getByRole("heading", { name: "Data issues" })).toBeVisible();
    },
  );
  await say(
    "Data and quality",
    "Files are checked row by row. A bad row is quarantined with its reason and never reaches a model.",
    async () => {
      await page.waitForTimeout(2500);
      await page
        .getByRole("row", { name: /^northwind\.csv/ })
        .getByRole("button", { name: "Issues" })
        .click();
      await scrollTo(page, "#issues-h");
    },
  );

  await open(page, "Series explorer");
  await say(
    "Go back in time",
    "Choose an earlier evening, and the page shows only what was known then. Later corrections disappear. This keeps test scores honest.",
    async () => {
      await page.waitForTimeout(2000);
      await page.getByLabel("Known on the evening of").fill("2026-02-10");
      await page.waitForTimeout(1500);
      await scrollTo(page, "main .figures");
    },
  );

  await open(page, "Forecast studio");
  const runs = page.locator("label", { hasText: /^Run/ }).getByRole("combobox");
  await say(
    "Run a forecast",
    "The button freezes a snapshot and queues a job. The worker trains and reports each step live. It takes about a minute, so we cut to a finished run.",
    async () => {
      await page.getByRole("combobox", { name: "Backtest origins" }).selectOption("2");
      const finished = await runs.inputValue();
      await page.getByRole("button", { name: "Freeze snapshot & run" }).click();
      await page.waitForTimeout(6500);
      await runs.selectOption(finished);
      await expect(page.getByRole("heading", { name: "Backtest leaderboard" })).toBeVisible();
    },
  );
  await say(
    "Read the range",
    "The blue line is what happened. The dashed orange line is the forecast, and the band shows where demand should usually land.",
    () => scrollTo(page, ".legend"),
  );
  await say(
    "Compare with a simple rule",
    "Every model competes with \u201Csame as last week\u201D. The page also says how often the band was right, and flags it when that is too low.",
    () => scrollTo(page, "main section:has-text('Backtest leaderboard')"),
  );

  await open(page, "Decision lab");
  const cost = page.getByLabel(/^Shortage cost/);
  await say(
    "Choose the quantity",
    "The best number depends on the cost of each mistake. Watch it move as a missing portion becomes cheaper, then dearer.",
    async () => {
      await scrollTo(page, "main .toolbar");
      for (const value of ["1", "3", "6", "12", "20"]) {
        await cost.fill(value);
        await page.waitForTimeout(1300);
      }
    },
  );
  await say(
    "Respect the kitchen",
    "Sites can share one kitchen. The solver splits its capacity, and names the rule that fails when no plan is possible.",
    async () => {
      await scrollTo(page, "main .toolbar:has-text('Shared capacity')");
      await page.getByLabel("Shared capacity").fill("300");
      await page.getByRole("button", { name: "Solve allocation" }).click();
      await expect(page.getByText("optimal", { exact: true })).toBeVisible();
      await page.waitForTimeout(2600);
      await page.getByLabel("Shared capacity").fill("20");
      await page.getByLabel("Minimum fill rate %").fill("90");
      await page.getByRole("button", { name: "Solve allocation" }).click();
      await expect(page.getByText("infeasible", { exact: true })).toBeVisible();
    },
  );
  await say(
    "Then reality arrives",
    "Commit the plan and move the simulated clock one day. The real demand appears with the waste or shortage it caused, good or bad.",
    async () => {
      await cost.fill("6");
      await page.getByRole("button", { name: "Commit plan" }).click();
      await expect(page.getByRole("cell", { name: "pending" }).first()).toBeVisible();
      await page.getByRole("button", { name: /Advance simulated day/ }).click();
      await expect(page.getByRole("cell", { name: "pending" })).toHaveCount(0);
      await scrollTo(page, "main section:has-text('Plans and simulated outcomes')");
    },
  );

  await open(page, "Experiments");
  await say(
    "Test the rule",
    "Before a new ordering rule is trusted, it runs against the old one in a simulated experiment with validity checks.",
    async () => {
      await page.waitForTimeout(2200);
      await scrollTo(page, "main section:has(.tag)");
    },
  );
  await open(page, "Drift");
  await say(
    "Watch for change",
    "Demand habits change. This page compares recent errors and inputs with the past.",
  );
  await open(page, "Model registry");
  await say(
    "Replace a model safely",
    "A new model must first beat the current one in a shadow comparison. Then a second person has to approve that exact file.",
    async () => {
      await page.waitForTimeout(2500);
      await scrollTo(page, "main section:nth-of-type(2)");
    },
  );
  await say(
    "Light or dark",
    "Both themes and a 320-pixel phone screen pass the automated accessibility checks.",
    async () => {
      await page.evaluate(() => window.scrollTo({ top: 0, behavior: "smooth" }));
      await page.waitForTimeout(700);
      await page.getByRole("button", { name: "Dark theme" }).click();
    },
  );
  await card(
    `<div style="font:400 104px/1 'Peace Sans'">CHRONOS <span style="${FORECAST}">X</span></div>
     <div style="font:400 60px/1.1 'Peace Sans';color:#2f4bd6">Decide tomorrow, tonight.</div>
     <div>Quick start, measured results and known limits are in the README. All data is synthetic.</div>`,
    5,
  );
  await page.screencast.stop();
});
