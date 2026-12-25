import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { chromium, webkit } from "playwright";

const url = new URL(process.env.LODGE_BROWSER_TEST_URL);
assert(
  ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname),
  "Use an isolated local preview",
);
const project = url.pathname.match(/\/projects\/([^/]+)/)?.[1];
assert(project, "Provide a project Library URL with an existing chat");
execFileSync(
  path.join(os.homedir(), ".codex/bin/codex-browser-guard"),
  ["check"],
  { stdio: "inherit" },
);
const directory =
  process.env.LODGE_BROWSER_ARTIFACT_DIR || "/tmp/lodge-studio-loading";
fs.mkdirSync(directory, { recursive: true });
const engine = process.env.PROOF_ENGINE || "Chrome";
const browser = await (engine === "WebKit"
  ? webkit.launch({ headless: true })
  : chromium.launch({ channel: "chrome", headless: true }));
const deferred = () => {
  let resolve;
  const promise = new Promise((done) => {
    resolve = done;
  });
  return { promise, resolve };
};
const results = [];
let page;
const rect = (locator) =>
  locator.evaluate((el) => {
    const { x, y, width, height } = el.getBoundingClientRect();
    return { x, y, width, height };
  });
try {
  const context = await browser.newContext();
  const login = await context.request.post(
    new URL("/api/auth/login", url).href,
    {
      data: {
        email: process.env.LODGE_BROWSER_TEST_EMAIL || "admin@lodge.local",
        password: process.env.LODGE_BROWSER_TEST_PASSWORD || "admin",
      },
    },
  );
  assert(login.ok(), `Local login failed: ${login.status()}`);
  for (const scenario of ["normal", "split", "narrow"]) {
    page = await context.newPage();
    await page.setViewportSize(
      scenario === "narrow"
        ? { width: 600, height: 800 }
        : { width: 1920, height: 1080 },
    );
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
    await page.goto(url.href, { waitUntil: "domcontentloaded" });
    await page.getByRole("tab", { name: "Library", exact: true }).click();
    const existing = page.getByRole("tab", {
      name: "Ontology Studio",
      exact: true,
    });
    if (await existing.count()) {
      await existing.getByRole("button").click();
      await existing.waitFor({ state: "detached" });
      await page.getByRole("tab", { name: "Library", exact: true }).click();
    }
    await page
      .getByRole("row")
      .filter({ hasText: "Account directory" })
      .first()
      .waitFor();
    if (scenario === "split") {
      await page
        .getByRole("button", { name: "Show the agent chat panel", exact: true })
        .click();
      await page
        .getByRole("button", { name: "Show the agent chat panel", exact: true })
        .waitFor({ state: "hidden" });
    }
    await page
      .getByRole("tablist", { name: "Workspace tabs", exact: true })
      .evaluate(async (el) => {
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
    const admission = deferred(),
      metadata = deferred(),
      records = deferred();
    let metadataRequests = 0;
    const phases = [];
    await page.route(`**/api/research/conversations/*/tabs`, async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      const response = await route.fetch();
      await admission.promise;
      await route.fulfill({ response });
    });
    await page.route(`**/api/ontology-workspaces/${project}`, async (route) => {
      metadataRequests++;
      const response = await route.fetch();
      await metadata.promise;
      await route.fulfill({ response });
    });
    await page.route(
      `**/api/projects/${project}/workspace?**`,
      async (route) => {
        if (
          !new URL(route.request().url()).searchParams
            .getAll("kind")
            .includes("entity")
        )
          return route.continue();
        const response = await route.fetch();
        await records.promise;
        await route.fulfill({ response });
      },
    );
    await page
      .getByRole("button", { name: "Ontology Studio", exact: true })
      .click();
    await page
      .getByRole("status")
      .filter({ hasText: "Loading workspace..." })
      .waitFor();
    assert.equal(
      await page
        .getByRole("row")
        .filter({ hasText: "Account directory" })
        .count(),
      0,
      "Previous Library must be hidden during admission",
    );
    const strip = page.getByRole("tablist", {
      name: "Workspace tabs",
      exact: true,
    });
    const stripBefore = await rect(strip);
    phases.push("admission skeleton");
    admission.resolve();
    const root = page.getByTestId("ontology-studio-root");
    await root.waitFor();
    await root
      .getByRole("status", { name: "Loading workspace...", exact: true })
      .waitFor();
    const metadataRows = root.getByRole("status", {
      name: "Loading workspace...",
      exact: true,
    });
    const metadataRow = await rect(
      metadataRows.locator(":scope > div").first(),
    );
    phases.push("metadata skeleton");
    metadata.resolve();
    const recordRows = page.getByRole("status", {
      name: "Loading records…",
      exact: true,
    });
    await recordRows.waitFor();
    const recordLoadingRow = await rect(
      recordRows.locator(":scope > div").first(),
    );
    assert.deepEqual(
      recordLoadingRow,
      metadataRow,
      "Metadata and Records skeleton rows must occupy the same slots",
    );
    const toolbar = page.getByRole("toolbar", {
      name: "Record controls",
      exact: true,
    });
    const toolbarBefore = await rect(toolbar);
    phases.push("records skeleton");
    records.resolve();
    const first = page
      .getByRole("grid", { name: "Records", exact: true })
      .getByRole("row")
      .first();
    await first.waitFor();
    assert.deepEqual(
      await rect(first),
      recordLoadingRow,
      "Loaded rows must replace the skeleton without a layout jump",
    );
    assert.deepEqual(await rect(toolbar), toolbarBefore);
    assert.deepEqual(await rect(strip), stripBefore);
    assert.equal(
      metadataRequests,
      1,
      "Use a production build: a fresh Studio needs one metadata read",
    );
    assert.equal(
      await page.evaluate(
        () => document.documentElement.scrollWidth > innerWidth,
      ),
      false,
    );
    const runtime = deferred(),
      model = deferred();
    await page.route(
      `**/api/ontology-workspaces/${project}/runtime?**`,
      async (route) => {
        const response = await route.fetch();
        await runtime.promise;
        await route.fulfill({ response });
      },
    );
    await page.route(
      `**/api/ontology-workspaces/${project}/model`,
      async (route) => {
        const response = await route.fetch();
        await model.promise;
        await route.fulfill({ response });
      },
    );
    await page.getByRole("tab", { name: "Operations", exact: true }).click();
    // The board is the default; the lifecycle graph opens on request.
    await page.getByRole("button", { name: "Show lifecycle graph" }).click();
    const graph = page.getByTestId("operations-lifecycle-graph");
    await graph.waitFor();
    const graphBefore = await rect(graph);
    await page.getByRole("status", { name: "Loading…", exact: true }).waitFor();
    runtime.resolve();
    model.resolve();
    await page.waitForFunction(
      () =>
        document
          .querySelector('[data-testid="operations-lifecycle-graph"]')
          ?.getAttribute("aria-busy") === "false",
    );
    await page
      .getByRole("status", { name: "Loading…", exact: true })
      .waitFor({ state: "detached" });
    assert.deepEqual(
      await rect(graph),
      graphBefore,
      "Graph slot must remain fixed while model and runtime arrive",
    );
    await page.screenshot({
      path: path.join(directory, `${engine.toLowerCase()}-${scenario}.png`),
      animations: "disabled",
    });
    assert.deepEqual(errors, []);
    results.push({
      scenario,
      phases,
      metadataRequests,
      firstRow: recordLoadingRow,
      toolbar: toolbarBefore,
      graph: graphBefore,
      pageErrors: errors,
      layoutNotices: notices,
    });
    await page.close();
    page = null;
  }
  fs.writeFileSync(
    path.join(directory, `${engine.toLowerCase()}-proof.json`),
    JSON.stringify(
      {
        engine,
        results,
        delays:
          "Real local API responses held at admission, metadata, records, runtime and model",
      },
      null,
      2,
    ),
  );
  console.log(JSON.stringify({ engine, results }));
} catch (error) {
  if (page)
    await page.screenshot({
      path: path.join(directory, `${engine.toLowerCase()}-failure.png`),
    });
  throw error;
} finally {
  await browser.close();
}
