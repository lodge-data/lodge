#!/usr/bin/env node
/**
 * Run the README quickstart exactly as written, against the packed tarball,
 * in a fresh directory outside this repository, then open the result in a
 * real browser and check that the graph draws and a node can be clicked.
 *
 *   node scripts/check-consumer.mjs [--nodes 1000000] [--browser chromium|webkit]
 *                                   [--channel chrome] [--headed] [--keep]
 *
 * The one change made to the README commands: `npm install @lodge-labs/gpu-graph`
 * installs the tarball from `npm pack` instead of the registry, so this checks
 * the package as it would be published. `--nodes` swaps the graph size in the
 * layout command, to check larger graphs than the quickstart's.
 */

import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { chromium, webkit } from "playwright";

const PACKAGE_NAME = "@lodge-labs/gpu-graph";
const packageDir = resolve(import.meta.dirname, "..");

const { values } = parseArgs({
  options: {
    nodes: { type: "string" },
    browser: { type: "string", default: "chromium" },
    channel: { type: "string" },
    headed: { type: "boolean", default: false },
    keep: { type: "boolean", default: false },
    port: { type: "string", default: "21169" },
    screenshot: { type: "string" },
  },
});

function fail(message) {
  console.error(`check-consumer: ${message}`);
  process.exit(1);
}

/** The bash and ts code blocks under the README's Quickstart heading. */
function quickstartBlocks() {
  const readme = readFileSync(join(packageDir, "README.md"), "utf8");
  const start = readme.indexOf("\n## Quickstart\n");
  if (start < 0) fail("README.md has no Quickstart section");
  const end = readme.indexOf("\n## ", start + 1);
  const section = readme.slice(start, end < 0 ? undefined : end);
  const blocks = [...section.matchAll(/```(\w+)\n([\s\S]*?)```/g)];
  const bash = blocks.find(([, lang]) => lang === "bash")?.[2];
  const ts = blocks.find(([, lang]) => lang === "ts")?.[2];
  if (!bash || !ts) fail("the Quickstart needs one bash block and one ts block");
  return { commands: bash.trim().split("\n"), mainTs: ts };
}

function run(command, cwd) {
  console.error(`$ ${command}`);
  const result = spawnSync(command, { cwd, shell: true, stdio: "inherit" });
  if (result.status !== 0) fail(`command failed (exit ${result.status}): ${command}`);
}

function packTarball(destination) {
  const result = spawnSync("npm", ["pack", "--pack-destination", destination], {
    cwd: packageDir,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  });
  if (result.status !== 0) fail("npm pack failed");
  const name = readdirSync(destination).find((file) => file.endsWith(".tgz"));
  if (!name) fail("npm pack wrote no tarball");
  return join(destination, name);
}

// Readiness is a served page, not a log line: Vite colors its startup banner
// on CI (GitHub Actions turns color on), which splits the URL with escape codes.
async function startPreview(cwd, port) {
  const server = spawn("npx", ["vite", "preview", "--host", "127.0.0.1", "--port", port, "--strictPort"], {
    cwd,
    stdio: ["ignore", "inherit", "inherit"],
  });
  let exitCode = null;
  server.on("exit", (code) => {
    exitCode = code;
  });
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (exitCode !== null) throw new Error(`vite preview exited with ${exitCode}`);
    try {
      const response = await fetch(`http://127.0.0.1:${port}/`);
      if (response.ok) return server;
    } catch {
      // Not listening yet.
    }
    await new Promise((resolveDelay) => setTimeout(resolveDelay, 250));
  }
  server.kill();
  throw new Error("vite preview did not serve the page in 30 s");
}

/** Share of screenshot pixels that differ from the page background. */
async function drawnShare(page) {
  const png = (await page.screenshot()).toString("base64");
  return page.evaluate(async (data) => {
    const image = new Image();
    image.src = `data:image/png;base64,${data}`;
    await image.decode();
    const canvas = new OffscreenCanvas(image.width, image.height);
    const context = canvas.getContext("2d");
    context.drawImage(image, 0, 0);
    const pixels = context.getImageData(0, 0, image.width, image.height).data;
    const [r0, g0, b0] = [pixels[0], pixels[1], pixels[2]];
    let drawn = 0;
    for (let index = 0; index < pixels.length; index += 4) {
      const delta = Math.abs(pixels[index] - r0) + Math.abs(pixels[index + 1] - g0) + Math.abs(pixels[index + 2] - b0);
      if (delta > 24) drawn += 1;
    }
    return drawn / (pixels.length / 4);
  }, png);
}

async function checkInBrowser(url) {
  const engine = values.browser === "webkit" ? webkit : chromium;
  const browser = await engine.launch({
    headless: !values.headed,
    ...(values.channel ? { channel: values.channel } : {}),
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    const errors = [];
    const clicks = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", async (message) => {
      if (message.type() === "error") errors.push(message.text());
      if (message.type() !== "log" || message.args().length === 0) return;
      // Every logged value is kept: the quickstart logs null for a click that
      // picked no node, which is a different failure from no click at all.
      clicks.push(await message.args()[0].jsonValue().catch((error) => `unserializable: ${error}`));
    });
    const started = Date.now();
    await page.goto(url, { waitUntil: "load" });
    await page.locator("canvas").first().waitFor({ state: "visible", timeout: 60_000 });
    // Wait for the first window to be drawn: the screen stops being blank.
    let share = 0;
    while (Date.now() - started < 60_000) {
      share = await drawnShare(page);
      if (share > 0.01) break;
      await page.waitForTimeout(250);
    }
    const drawnMs = Date.now() - started;
    if (values.screenshot) await page.screenshot({ path: values.screenshot });
    // Find a node under the cursor (the renderer shows a pointer there) and click it.
    // deck.gl picks hover on the next frame, so the cursor read right after a
    // move can belong to the previous position: confirm each candidate (and the
    // point before it) after two frames have drawn.
    const pointerAt = async (x, y, settle) => {
      await page.mouse.move(x, y);
      return page.evaluate(async (wait) => {
        if (wait) {
          for (let frame = 0; frame < 2; frame += 1) {
            await new Promise((resolveFrame) => requestAnimationFrame(resolveFrame));
          }
        }
        return getComputedStyle(document.querySelector("canvas")).cursor === "pointer";
      }, settle);
    };
    let hit = null;
    let previous = null;
    for (let y = 120; y <= 680 && !hit; y += 16) {
      for (let x = 160; x <= 1120 && !hit; x += 16) {
        if (await pointerAt(x, y, false)) {
          for (const candidate of [previous, { x, y }]) {
            if (!hit && candidate && (await pointerAt(candidate.x, candidate.y, true))) hit = candidate;
          }
        }
        previous = { x, y };
      }
    }
    if (hit) {
      await page.mouse.click(hit.x, hit.y);
      const clickDeadline = Date.now() + 5_000;
      while (clicks.length === 0 && Date.now() < clickDeadline) await page.waitForTimeout(100);
    }
    return { drawnShare: share, drawnMs, hit, clicks, errors };
  } finally {
    await browser.close();
  }
}

const { commands, mainTs } = quickstartBlocks();
const workDir = mkdtempSync(join(tmpdir(), "gpu-graph-consumer-"));
let server = null;
try {
  const tarball = packTarball(workDir);
  let cwd = workDir;
  for (const original of commands) {
    let command = original;
    if (command.startsWith("cd ")) {
      cwd = resolve(cwd, command.slice(3).trim());
      console.error(`$ ${command}`);
      continue;
    }
    if (command.startsWith("npm install ") && command.includes(PACKAGE_NAME)) {
      command = command.replace(PACKAGE_NAME, tarball);
    }
    if (values.nodes && command.includes("--synthetic")) {
      command = command.replace(/--synthetic \d+/, `--synthetic ${values.nodes}`);
    }
    run(command, cwd);
  }
  writeFileSync(join(cwd, "src", "main.ts"), mainTs);
  // The template's build runs its own tsc first, so this also checks the
  // shipped types against a consumer's TypeScript.
  run("npm run build", cwd);
  server = await startPreview(cwd, values.port);
  const result = await checkInBrowser(`http://127.0.0.1:${values.port}/`);
  console.log(JSON.stringify({ browser: values.browser, channel: values.channel ?? null, nodes: values.nodes ?? "quickstart", ...result }, null, 2));
  if (result.errors.length > 0) fail(`browser errors: ${result.errors.join(" | ")}`);
  if (result.drawnShare <= 0.01) fail("the graph did not draw");
  if (!result.hit) fail("no node found under the cursor");
  if (result.clicks.length === 0) fail("clicking a node logged nothing");
  if (!result.clicks.some((value) => value && typeof value.id === "number")) {
    fail("clicking a node logged no node (the click picked nothing under the pointer)");
  }
  console.error("check-consumer: ok");
} finally {
  server?.kill();
  if (values.keep) console.error(`check-consumer: kept ${workDir}`);
  else rmSync(workDir, { recursive: true, force: true });
}
