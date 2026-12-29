import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

test("a Harbor session cannot read Northwind objects through the browser origin", async ({ browser }) => {
  const north = await browser.newPage();
  await signIn(north);
  const runs = await north.request.get("/api/v1/runs");
  const series = await north.request.get("/api/v1/series");
  const runId: string | undefined = (await runs.json()).items[0]?.id;
  const seriesId: string = (await series.json()).items[0].id;

  const harbor = await browser.newPage();
  await signIn(harbor, "analyst@harbor.demo");
  expect((await harbor.request.get(`/api/v1/series/${seriesId}/history`)).status()).toBe(404);
  if (runId) {
    expect((await harbor.request.get(`/api/v1/runs/${runId}`)).status()).toBe(404);
    expect((await harbor.request.get(`/api/v1/runs/${runId}/events`)).status()).toBe(404);
  }
  const own = await (await harbor.request.get("/api/v1/series")).json();
  expect(own.items.map((s: { id: string }) => s.id)).not.toContain(seriesId);
});
