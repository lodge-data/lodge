/**
 * Run the demo's benchmark in a real Chrome and write the results as JSON.
 *
 *   npm run bench -- --url http://127.0.0.1:21168 --graph g1m --runs 3
 *
 * Start the demo first (npm run demo). The browser is the installed Google
 * Chrome, launched with a visible window: a hidden or background page has its
 * frames throttled, which would measure the throttle instead of the renderer.
 */

import { writeFile, mkdir } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { parseArgs } from "node:util";
import { chromium } from "playwright";
import type { BenchResult } from "../demo/bench-types.ts";

const { values } = parseArgs({
  options: {
    url: { type: "string", default: "http://127.0.0.1:21168" },
    graph: { type: "string", default: "g1m" },
    runs: { type: "string", default: "3" },
    width: { type: "string", default: "1440" },
    height: { type: "string", default: "900" },
    out: { type: "string" },
  },
});

const runs = Number(values.runs);
const width = Number(values.width);
const height = Number(values.height);
const browser = await chromium.launch({
  channel: "chrome",
  headless: false,
  args: [
    // Keep a window that loses focus from being throttled mid-run.
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
    "--disable-backgrounding-occluded-windows",
  ],
});
const results: BenchResult[] = [];
try {
  for (let run = 0; run < runs; run += 1) {
    const context = await browser.newContext({
      viewport: { width, height },
      deviceScaleFactor: 2,
    });
    const page = await context.newPage();
    await page.goto(`${values.url}/?graph=${values.graph}&bench=1`, { waitUntil: "load" });
    // These callbacks run inside the page, so they read the demo's result slot
    // inline: a helper defined here would not exist there.
    await page.waitForFunction(
      () => (window as { __gpuGraphBench?: unknown }).__gpuGraphBench !== undefined,
      null,
      { timeout: 300_000 },
    );
    const result = (await page.evaluate(
      () => (window as { __gpuGraphBench?: unknown }).__gpuGraphBench,
    )) as
      | BenchResult
      | { error: string };
    await context.close();
    if ("error" in result) throw new Error(`benchmark failed: ${result.error}`);
    results.push(result);
    console.error(
      `run ${run + 1}/${runs}: ` +
        result.modes
          .map((m) => `${m.mode} ${m.fps.toFixed(1)} fps p95 ${m.frameMsP95.toFixed(1)} ms`)
          .join(", "),
    );
  }
} finally {
  await browser.close();
}

const out = resolve(values.out ?? `bench/results/${values.graph}.json`);
await mkdir(dirname(out), { recursive: true });
await writeFile(out, `${JSON.stringify({ measuredAt: new Date().toISOString(), runs: results }, null, 2)}\n`);
console.error(`wrote ${out}`);
