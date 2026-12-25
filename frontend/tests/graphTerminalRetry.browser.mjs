import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch({ headless: true, channel: process.env.PLAYWRIGHT_CHANNEL });
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", (err) => errors.push(err.message));
  await page.clock.install();
  let status = "dead_letter";
  let failWrite = true;
  let reads = 0;
  let writes = 0;
  let releaseWrite;
  const projection = () => ({
    status: "missing", can_recompute: true,
    execution: { id: "fixture-job", status, last_error: "Fixture graph failure" },
  });
  await page.route((url) => url.pathname.startsWith("/api/"), async (route) => {
    const request = route.request();
    if (request.url().includes("/network/graph/projection/recompute")) {
      assert.equal(request.method(), "POST");
      writes++;
      if (failWrite) {
        failWrite = false;
        await route.fulfill({ status: 503, json: { detail: "Retry unavailable" } });
        return;
      }
      await new Promise((resolve) => { releaseWrite = resolve; });
      status = "queued";
      await route.fulfill({ json: { graph_projection: projection() } });
    } else if (request.url().includes("/network/graph/binary?")) {
      reads++;
      await route.fulfill({ status: 202, json: { detail: {
        message: "network binary graph projection is being prepared",
        graph_projection: projection(),
      } } });
    } else {
      errors.push(`Unexpected fixture API: ${request.url()}`);
      await route.abort();
    }
  });
  await page.goto(`${process.env.GRAPH_RETRY_URL}/tests/fixtures/graph-terminal-retry.html`);
  const retry = page.getByRole("button", { name: "Recompute graph projection" });
  await page.getByText("Projection failed", { exact: true }).waitFor();
  assert.equal(await retry.isEnabled(), true);
  const terminalReads = reads;
  await page.clock.runFor(10_000);
  assert.equal(reads, terminalReads, "Terminal job must not poll forever");
  await retry.click();
  await page.getByText("Retry unavailable", { exact: true }).waitFor();
  assert.equal(await retry.isEnabled(), true, "Failed request must remain retryable");
  await retry.click();
  await page.waitForFunction(() => document.querySelector('[aria-label="Recompute graph projection"]')?.disabled);
  assert.equal(writes, 2);
  releaseWrite();
  await page.getByText("Projection queued", { exact: true }).waitFor();
  assert.equal(await retry.isDisabled(), true);
  status = "running";
  await page.clock.runFor(4000);
  await page.getByText("Projection running", { exact: true }).waitFor();
  assert.equal(await retry.isDisabled(), true);
  status = "dead_letter";
  await page.clock.runFor(4000);
  await page.getByText("Projection failed", { exact: true }).waitFor();
  assert.equal(await retry.isEnabled(), true);
  await page.getByRole("button", { name: "Load full graph", exact: true }).click();
  await page.getByText("Fixture graph failure", { exact: true }).waitFor();
  const fullTerminalReads = reads;
  await page.clock.runFor(10_000);
  assert.equal(reads, fullTerminalReads, "Full projection terminal job must stop polling");
  assert.equal(await retry.isEnabled(), true);
  assert.deepEqual(errors, []);
  console.log(JSON.stringify({ result: "PASS", reads, writes, errors }));
  await page.close();
} finally {
  await browser.close();
}
