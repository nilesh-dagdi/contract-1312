import { test, expect } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const BASE = process.env.CZ_BASE_URL || "http://localhost:18096";

test("health and model policy", async ({ request }) => {
  const res = await request.get("/api/health");
  expect(res.ok()).toBeTruthy();
  const body = await res.json();
  expect(body.env_only_models).toBeTruthy();
  expect(body.ollama.reachable).toBeTruthy();
  expect(body.ollama.llm_present).toBeTruthy();
  expect(body.ollama.vlm_present).toBeTruthy();
  expect(body.retrieval.embedding_provider).toBe("none");
  expect(body.retrieval.rerank).toBeFalsy();
});

test("upload rejects forged PDF", async ({ page }) => {
  const file = path.join(os.tmpdir(), `cz-forged-${Date.now()}.pdf`);
  fs.writeFileSync(file, "not a pdf");
  await page.goto("/");
  await page.setInputFiles("input[type=file]", file);
  await expect(page.locator(".banner.bad")).toContainText("not a PDF", { timeout: 15000 });
  fs.unlinkSync(file);
});

test("review workspace highlights evidence", async ({ page, request }) => {
  const list = await (await request.get("/api/documents")).json();
  const done = list.filter((d) => d.status === "done");
  expect(done.length).toBeGreaterThan(0);
  const doc = done.find((d) => d.filename.toLowerCase().includes("siddharth")) || done[0];

  await page.goto("/");
  await page.locator(".docitem").filter({ hasText: doc.filename.slice(0, 12) }).first().click();
  await expect(page.locator(".card")).toHaveCount(14, { timeout: 30000 });

  const cards = page.locator(".card");
  const n = await cards.count();
  let found = false;
  for (let i = 0; i < n && !found; i++) {
    const card = cards.nth(i);
    const chip = card.locator(".evchip").first();
    if ((await chip.count()) === 0) continue;
    await chip.click();
    await page.waitForTimeout(400);
    const boxes = page.locator(".page-stage .evbox");
    if ((await boxes.count()) > 0) found = true;
  }
  expect(found, "at least one card highlights evidence on the page").toBeTruthy();

  await page.locator(".tab", { hasText: "Review" }).click();
  await page.locator(".tab", { hasText: "All" }).click();
});

test("export endpoints stream json and csv", async ({ request }) => {
  const list = await (await request.get("/api/documents")).json();
  const done = list.filter((d) => d.status === "done");
  expect(done.length).toBeGreaterThan(0);
  const id = done[0].id;
  const json = await request.get(`/api/documents/${id}/export?format=json`);
  expect(json.ok()).toBeTruthy();
  const body = await json.json();
  expect(body.fields.length).toBe(14);
  const csv = await request.get(`/api/documents/${id}/export?format=csv`);
  expect(csv.headers()["content-type"]).toContain("text/csv");
});
