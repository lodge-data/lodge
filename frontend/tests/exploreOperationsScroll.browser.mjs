import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { chromium, webkit } from "playwright";

const url = new URL(process.env.LODGE_BROWSER_TEST_URL);
assert(
  ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname),
  "Use an isolated local preview",
);
const project = url.pathname.match(/\/projects\/([^/]+)/)?.[1];
assert(project, "Provide a project workbench URL");
const guard = path.join(os.homedir(), ".codex/bin/codex-browser-guard");
if (fs.existsSync(guard)) execFileSync(guard, ["check"], { stdio: "inherit" });
const directory =
  process.env.LODGE_BROWSER_ARTIFACT_DIR || "/tmp/lodge-operations-scroll";
fs.mkdirSync(directory, { recursive: true });
const engine = process.env.PROOF_ENGINE || "Chrome";
const browser = await (engine === "WebKit"
  ? webkit.launch({ headless: true })
  : chromium.launch({ channel: "chrome", headless: true }));
const states = [{ name: "draft", display_name: "Draft", terminal: false }];
const type = {
  name: "alert_rule",
  display_name: "Alert rule",
  icon: null,
  states,
  loaded_count: 13,
  open_operation_count: 0,
  pending_approval_count: 0,
};
const objects = Array.from({ length: 13 }, (_, i) => ({
  id: `10000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`,
  entity_type: type.name,
  entity_type_display_name: type.display_name,
  canonical_name: `Alert rule ${String(i + 1).padStart(2, "0")}`,
  state: "draft",
  state_display_name: "Draft",
  state_visibility: "accessible",
  state_context: {},
  properties: {
    scope: "Local regression fixture",
    condition: "Review threshold",
  },
  policy: null,
  created_at: "2026-01-01T12:00:00Z",
  updated_at: "2026-01-01T12:00:00Z",
  open_operation_count: 0,
  pending_approval_count: 0,
  latest_operation: null,
  related_entities: [],
  related_entities_truncated: false,
}));
const results = [];
let page;
try {
  page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  page.setDefaultTimeout(20000);
  const errors = [],
    notices = [];
  page.on("pageerror", (error) =>
    (error.message ===
    "ResizeObserver loop completed with undelivered notifications."
      ? notices
      : errors
    ).push(error.message),
  );
  const login = await page.request.post(new URL("/api/auth/login", url).href, {
    data: {
      email: process.env.LODGE_BROWSER_TEST_EMAIL || "admin@lodge.local",
      password: process.env.LODGE_BROWSER_TEST_PASSWORD || "admin",
    },
  });
  assert(login.ok(), `Local login failed: ${login.status()}`);
  await page.route(
    `**/api/ontology-workspaces/${project}/runtime?**`,
    (route) =>
      route.fulfill({
        json: { object_types: [type], objects, truncated: false },
      }),
  );
  await page.route(`**/api/ontology-workspaces/${project}/model`, (route) =>
    route.fulfill({
      json: {
        objects: [
          {
            name: type.name,
            display_name: type.display_name,
            icon: null,
            stratum: "operational",
            enabled: true,
            states,
          },
        ],
        world_types: [],
        actions: [],
        edges: [],
      },
    }),
  );
  await page.goto(url.href, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Explore", exact: true }).click();
  await page.getByRole("tab", { name: "Operations", exact: true }).click();
  await page.getByRole("button", { name: "Board", exact: true }).click();
  await page.getByRole("button", { name: /^Alert rule 01/ }).waitFor();
  const first = page.getByRole("button", { name: /^Alert rule 01/ });
  const last = page.getByRole("button", { name: /^Alert rule 13/ });
  const lane = first.locator("..");
  const header = page
    .getByRole("combobox", { name: "Object Types", exact: true })
    .locator("..");
  const graph = page.locator(".react-flow");
  await graph.waitFor();
  const rect = (locator) =>
    locator.evaluate((el) => {
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    });
  for (const scenario of ["normal", "split", "narrow"]) {
    if (scenario === "split")
      await page
        .getByRole("button", { name: "Show the agent chat panel", exact: true })
        .click();
    if (scenario === "narrow") {
      await page.goto(url.href, { waitUntil: "domcontentloaded" });
      await page.getByRole("button", { name: "Explore", exact: true }).click();
      await page.getByRole("tab", { name: "Operations", exact: true }).click();
      await page.getByRole("button", { name: "Board", exact: true }).click();
      await first.waitFor();
      await page.setViewportSize({ width: 600, height: 800 });
    }
    await graph.evaluate(async (el) => {
      let previous = "",
        stable = 0;
      for (let frame = 0; frame < 120 && stable < 10; frame++) {
        await new Promise(requestAnimationFrame);
        const current = JSON.stringify(el.getBoundingClientRect());
        stable = current === previous ? stable + 1 : 0;
        previous = current;
      }
      if (stable < 10) throw new Error("Pane did not settle");
    });
    await lane.evaluate((el) => {
      el.scrollTop = 0;
    });
    const before = {
      header: await rect(header),
      graph: await rect(graph),
      lane: await lane.evaluate((el) => ({
        clientHeight: el.clientHeight,
        scrollHeight: el.scrollHeight,
      })),
    };
    assert(
      before.lane.clientHeight > 0 &&
        before.lane.scrollHeight > before.lane.clientHeight,
      `${scenario}: card list does not have a bounded scroll area: ${JSON.stringify(before)}`,
    );
    await lane.hover();
    await page.mouse.wheel(0, 20000);
    await page.waitForFunction(() => {
      const card = [...document.querySelectorAll("button")].find((el) =>
        el.textContent.includes("Alert rule 13"),
      );
      if (!card) return false;
      const lane = card.parentElement,
        a = card.getBoundingClientRect(),
        b = lane.getBoundingClientRect();
      return (
        lane.scrollTop > 0 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1
      );
    });
    const after = {
      header: await rect(header),
      graph: await rect(graph),
      scrollTop: await lane.evaluate((el) => el.scrollTop),
    };
    assert.deepEqual(after.header, before.header, `${scenario}: toolbar moved`);
    assert.deepEqual(after.graph, before.graph, `${scenario}: graph moved`);
    assert.equal(
      await page.evaluate(() => scrollY),
      0,
      `${scenario}: page scrolled`,
    );
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      ),
      false,
      `${scenario}: page overflows horizontally`,
    );
    await lane.evaluate((el) => {
      el.scrollTop = 0;
    });
    await last.focus();
    assert(
      await last.evaluate((el) => {
        const a = el.getBoundingClientRect(),
          b = el.parentElement.getBoundingClientRect();
        return a.top >= b.top - 1 && a.bottom <= b.bottom + 1;
      }),
      `${scenario}: keyboard focus cannot reveal last card`,
    );
    await page.screenshot({
      path: path.join(directory, `${engine.toLowerCase()}-${scenario}.png`),
      animations: "disabled",
    });
    await page.getByRole("tab", { name: "Records", exact: true }).click();
    const records = page.getByRole("grid", { name: "Records", exact: true });
    await records.getByRole("row").first().waitFor();
    const recordBounds = await page
      .getByRole("toolbar", { name: "Record controls", exact: true })
      .evaluate((el) => {
        const pane = el.parentElement;
        return {
          width: pane.getBoundingClientRect().width,
          available: pane.parentElement.getBoundingClientRect().width,
        };
      });
    assert(
      Math.abs(recordBounds.width - recordBounds.available) < 1,
      `${scenario}: Records does not fill its pane: ${JSON.stringify(recordBounds)}`,
    );
    assert(
      (await records.boundingBox()).width >
        Math.min(300, recordBounds.available - 24),
      `${scenario}: Records grid collapsed`,
    );
    await page.getByRole("tab", { name: "Operations", exact: true }).click();
    await page.getByRole("button", { name: "Board", exact: true }).click();
    await first.waitFor();
    results.push({
      scenario,
      recordBounds,
      before,
      after,
      thirteenthCardVisible: true,
      keyboardFocusRevealsCard: true,
    });
  }
  assert.deepEqual(errors, []);
  const proof = {
    engine,
    url: url.href,
    fixture:
      "13 synthetic runtime objects; only runtime/model GET responses intercepted",
    sourceSha256: createHash("sha256")
      .update(
        fs.readFileSync(
          new URL(
            "../src/modules/ontology-studio/ExploreSection.tsx",
            import.meta.url,
          ),
        ),
      )
      .digest("hex"),
    results,
    pageErrors: errors,
    layoutNotices: notices,
  };
  fs.writeFileSync(
    path.join(directory, `${engine.toLowerCase()}-proof.json`),
    JSON.stringify(proof, null, 2),
  );
  console.log(JSON.stringify(proof));
} catch (error) {
  if (page)
    await page.screenshot({
      path: path.join(directory, `${engine.toLowerCase()}-failure.png`),
      animations: "disabled",
    });
  throw error;
} finally {
  await browser.close();
}
