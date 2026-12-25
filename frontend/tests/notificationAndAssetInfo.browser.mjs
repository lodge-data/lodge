import { execFileSync } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";
import { chromium } from "playwright";
import verifyNotifications from "./notificationReadState.browser.mjs";
import verifyLayout from "./assetInfoLayout.browser.mjs";

const baseUrl = process.env.LODGE_VERIFY_BASE_URL;
if (!baseUrl) throw new Error("Set LODGE_VERIFY_BASE_URL to the running Vite server.");
execFileSync(join(homedir(), ".codex/bin/codex-browser-guard"), ["check"], { stdio: "inherit" });
const browser = await chromium.launch({ headless: true, channel: "chrome" });
try {
  const page = await browser.newPage();
  await page.goto(`${baseUrl}/tests/fixtures/notification-read-state.html`);
  console.log(await verifyNotifications(page));
  await page.close();
  console.log(await verifyLayout(await browser.newPage(), baseUrl));
} finally {
  await browser.close();
}
