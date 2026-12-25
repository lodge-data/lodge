#!/usr/bin/env node
/**
 * Load URLs in WebKit and report anything the engine refused.
 *
 * WebKit is where Lodge keeps breaking and the one engine we could not check.
 * The app preview, the nested network renderer, and the CSP work around them
 * have each shipped a Safari-only regression: a MessagePort that never
 * started, a nested frame the policy refused, a sandboxed document whose
 * opaque origin could not satisfy 'self'. Chrome said all three were fine.
 *
 * These failures do not look like wrong output. They look like a blank pane
 * plus one console line, which is why the console is the assertion here rather
 * than any rendered content. A CSP refusal in particular is invisible to a
 * screenshot.
 *
 *   node scripts/smoke/verify-webkit.mjs https://lodgeplatform.com/login
 *
 * Uses the `playwright` package the frontend already depends on, so there is
 * no new dependency and nothing for vitest to accidentally collect. The engine
 * itself is a one-time download: npx playwright install webkit
 *
 * Exit 0 when every URL loaded clean, 1 when any reported a problem, 2 when
 * WebKit could not be launched at all (which is never "passed").
 */
import { createRequire } from "node:module";

// Resolve from frontend/, which is where playwright is installed.
const require = createRequire(new URL("../../frontend/package.json", import.meta.url));

// A page that is healthy must be able to pass, or the check gets ignored.
// An unauthenticated probe returning 401 and a missing optional asset are
// normal; they are not what Safari breaks on. The failures worth failing for
// are policy refusals, blocked frames and subresources, and uncaught
// exceptions, which is what the engine reports for every Safari-only bug this
// exists to catch. --strict reports the benign ones too.
const BENIGN = /Failed to load resource: the server responded with a status of (401|403|404)/i;
const SERIOUS = /Content Security Policy|Refused to|blocked|sandbox|cross-origin|not allowed|insecure/i;

const strict = process.argv.includes("--strict");
const urls = process.argv.slice(2).filter((value) => value !== "--strict");
if (urls.length === 0) {
  console.error("usage: node scripts/smoke/verify-webkit.mjs <url> [url...]");
  process.exit(2);
}

let webkit;
try {
  ({ webkit } = require("playwright"));
} catch (error) {
  console.error(`cannot load playwright from frontend/: ${error.message}`);
  process.exit(2);
}

let browser;
try {
  browser = await webkit.launch();
} catch (error) {
  console.error(`cannot launch WebKit: ${error.message}`);
  console.error("install the engine once with: cd frontend && npx playwright install webkit");
  process.exit(2);
}

let failed = 0;
try {
  for (const url of urls) {
    const context = await browser.newContext();
    const page = await context.newPage();
    const problems = [];
    const noted = [];
    page.on("console", (message) => {
      if (message.type() !== "error") return;
      const text = message.text();
      if (!strict && BENIGN.test(text) && !SERIOUS.test(text)) {
        noted.push(`console (ignored): ${text}`);
        return;
      }
      problems.push(`console: ${text}`);
    });
    page.on("pageerror", (error) => problems.push(`pageerror: ${error.message}`));
    page.on("requestfailed", (request) => {
      problems.push(
        `requestfailed: ${request.url()} (${request.failure()?.errorText ?? "unknown"})`,
      );
    });

    let status = 0;
    try {
      const response = await page.goto(url, { waitUntil: "domcontentloaded", timeout: 45_000 });
      status = response ? response.status() : 0;
      // Give deferred work (module graphs, frame handshakes, policy refusals)
      // a chance to report before the page is torn down.
      await page.waitForTimeout(2500);
    } catch (error) {
      problems.push(`navigation: ${error.message}`);
    }

    if (status >= 400) problems.push(`status: HTTP ${status}`);
    if (problems.length === 0) {
      const aside = noted.length ? ` (${noted.length} benign console error(s) ignored; --strict to show)` : "";
      console.log(`  ok    ${url} (HTTP ${status})${aside}`);
    } else {
      failed += 1;
      console.log(`  FAIL  ${url} (HTTP ${status})`);
      for (const problem of problems) console.log(`          ${problem}`);
    }
    await context.close();
  }
} finally {
  await browser.close();
}

if (failed > 0) {
  console.error(`\n${failed} URL(s) reported problems in WebKit`);
  process.exit(1);
}
console.log("\nevery URL loaded clean in WebKit");
