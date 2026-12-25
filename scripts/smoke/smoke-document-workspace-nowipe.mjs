#!/usr/bin/env node

import { createRequire } from "node:module";
import process from "node:process";

const require = createRequire(import.meta.url);

let playwright;
try {
  playwright = require("../frontend/node_modules/playwright");
} catch {
  console.error(
    "error: Playwright is not installed. Run `npm --prefix frontend ci` first.",
  );
  process.exit(2);
}

const { chromium, request } = playwright;

const baseUrl = normalizeBaseUrl(
  process.env.LODGE_SMOKE_BASE_URL || "http://localhost:5173",
);
const configuredProjectId = stringEnv("LODGE_SMOKE_PROJECT_ID");
const configuredWorkspaceId = stringEnv("LODGE_SMOKE_WORKSPACE_ID");
const email = stringEnv("LODGE_SMOKE_EMAIL");
const password = stringEnv("LODGE_SMOKE_PASSWORD");
const manualLogin = boolEnv("LODGE_SMOKE_MANUAL_LOGIN", false);
const headless = boolEnv("LODGE_SMOKE_HEADLESS", !manualLogin);
const timeoutMs = numberEnv("LODGE_SMOKE_TIMEOUT_MS", 60_000);
const marker = `lodge-smoke-${new Date().toISOString()}-${Math.random()
  .toString(16)
  .slice(2, 8)}`;
const seedText =
  stringEnv("LODGE_SMOKE_SEED_TEXT") ||
  [
    `Lodge document-workspace smoke seed ${marker}`,
    "",
    "This pre-existing text must survive opening the collaborative editor.",
  ].join("\n");

if (!configuredProjectId && !configuredWorkspaceId) {
  die(
    "Set LODGE_SMOKE_PROJECT_ID to create a smoke workspace, or LODGE_SMOKE_WORKSPACE_ID to reuse one.",
  );
}
if (!manualLogin && (!email || !password)) {
  die(
    "Set LODGE_SMOKE_EMAIL and LODGE_SMOKE_PASSWORD, or set LODGE_SMOKE_MANUAL_LOGIN=true.",
  );
}

const browser = await chromium.launch({ headless });
let context;
let api;

try {
  if (manualLogin) {
    context = await browser.newContext({ ignoreHTTPSErrors: true });
    const loginPage = await context.newPage();
    await loginPage.goto(`${baseUrl}/login`, {
      waitUntil: "domcontentloaded",
      timeout: timeoutMs,
    });
    console.error(
      "Complete login in the opened browser window; the smoke test will continue after login redirects away from /login.",
    );
    await loginPage.waitForFunction(
      () => !window.location.pathname.includes("/login"),
      null,
      { timeout: timeoutMs * 5 },
    );
    await loginPage.close();
    api = await request.newContext({
      baseURL: baseUrl,
      ignoreHTTPSErrors: true,
      storageState: await context.storageState(),
    });
  } else {
    api = await request.newContext({
      baseURL: baseUrl,
      ignoreHTTPSErrors: true,
    });
    await apiFetch(api, "POST", "/api/auth/login", {
      email,
      password,
    });
    context = await browser.newContext({
      ignoreHTTPSErrors: true,
      storageState: await api.storageState(),
    });
  }

  const workspace = await prepareWorkspace(api);
  const result = await exerciseWorkspaceInBrowser({
    api,
    context,
    projectId: workspace.project_id,
    workspaceId: workspace.id,
  });

  console.log(
    JSON.stringify(
      {
        ok: true,
        base_url: baseUrl,
        project_id: workspace.project_id,
        workspace_id: workspace.id,
        marker,
        final_text_length: result.finalText.length,
        console_errors: result.consoleErrors,
      },
      null,
      2,
    ),
  );
} catch (error) {
  console.error(
    `error: ${error instanceof Error ? error.message : String(error)}`,
  );
  process.exitCode = 1;
} finally {
  await api?.dispose();
  await context?.close();
  await browser.close();
}

async function prepareWorkspace(apiContext) {
  let workspace;
  if (configuredWorkspaceId) {
    workspace = await apiFetch(
      apiContext,
      "GET",
      `/api/document-workspaces/${configuredWorkspaceId}`,
    );
    if (configuredProjectId && workspace.project_id !== configuredProjectId) {
      fail(
        `workspace ${configuredWorkspaceId} belongs to project ${workspace.project_id}, not ${configuredProjectId}`,
      );
    }
  } else {
    workspace = await apiFetch(
      apiContext,
      "POST",
      `/api/projects/${configuredProjectId}/document-workspaces`,
      {
        name: `Smoke no-wipe ${new Date().toISOString()}`,
        content_format: "blocknote_json",
        materialized_text: seedText,
        materialized_json: {},
      },
    );
  }

  const seeded = await apiFetch(
    apiContext,
    "PATCH",
    `/api/document-workspaces/${workspace.id}`,
    {
      materialized_text: seedText,
      materialized_json: {},
    },
  );
  if (!seeded.materialized_text.includes(seedText.split("\n")[0])) {
    fail("workspace seed write did not round-trip through the API");
  }
  return seeded;
}

async function exerciseWorkspaceInBrowser({
  api: apiContext,
  context: browserContext,
  projectId,
  workspaceId,
}) {
  const page = await browserContext.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      consoleErrors.push(message.text());
    }
  });
  page.on("pageerror", (error) => {
    pageErrors.push(error.message);
  });

  await page.goto(
    `${baseUrl}/projects/${projectId}/document-workspaces/${workspaceId}`,
    { waitUntil: "domcontentloaded", timeout: timeoutMs },
  );
  await page
    .getByTestId("document-workspace-editor")
    .waitFor({ timeout: timeoutMs });
  await waitForBodyText(page, seedText.split("\n")[0]);

  const editable = page
    .getByTestId("document-workspace-editor")
    .locator('[contenteditable="true"]')
    .first();
  await editable.waitFor({ timeout: timeoutMs });
  await editable.click();
  await page.keyboard.press("Control+End");
  await page.keyboard.press("Enter");
  await page.keyboard.type(marker, { delay: 5 });

  const saveButton = page.getByRole("button", { name: /^Save$/ });
  await saveButton.waitFor({ timeout: timeoutMs });
  if (await saveButton.isEnabled()) {
    await saveButton.click();
  }

  const finalWorkspace = await waitForWorkspaceText(
    apiContext,
    workspaceId,
    (text) => text.includes(seedText.split("\n")[0]) && text.includes(marker),
  );

  await page.reload({ waitUntil: "domcontentloaded", timeout: timeoutMs });
  await page
    .getByTestId("document-workspace-editor")
    .waitFor({ timeout: timeoutMs });
  await waitForBodyText(page, seedText.split("\n")[0]);
  await waitForBodyText(page, marker);

  const blockingConsoleErrors = consoleErrors.filter(isBlockingConsoleError);
  if (pageErrors.length > 0 || blockingConsoleErrors.length > 0) {
    fail(
      [
        ...pageErrors.map((error) => `page error: ${error}`),
        ...blockingConsoleErrors.map((error) => `console error: ${error}`),
      ].join("\n"),
    );
  }

  return { finalText: finalWorkspace.materialized_text, consoleErrors };
}

async function waitForBodyText(page, text) {
  await page.waitForFunction(
    (expected) => document.body.innerText.includes(expected),
    text,
    { timeout: timeoutMs },
  );
}

async function waitForWorkspaceText(apiContext, workspaceId, predicate) {
  const started = Date.now();
  let lastText = "";
  while (Date.now() - started < timeoutMs) {
    const workspace = await apiFetch(
      apiContext,
      "GET",
      `/api/document-workspaces/${workspaceId}`,
    );
    lastText = workspace.materialized_text || "";
    if (predicate(lastText)) {
      return workspace;
    }
    await sleep(1000);
  }
  fail(
    `workspace text did not reach expected state within ${timeoutMs}ms; last length=${lastText.length}`,
  );
}

async function apiFetch(apiContext, method, path, data) {
  const response = await apiContext.fetch(path, {
    method,
    data,
    timeout: timeoutMs,
  });
  if (response.ok()) {
    if (response.status() === 204) return null;
    return response.json();
  }
  const body = await response.text();
  fail(`${method} ${path} failed with HTTP ${response.status()}: ${body}`);
}

function normalizeBaseUrl(value) {
  try {
    const url = new URL(value);
    return url.origin;
  } catch {
    die(`LODGE_SMOKE_BASE_URL is not a valid URL: ${value}`);
  }
}

function stringEnv(name) {
  const value = process.env[name];
  return value && value.trim() ? value.trim() : null;
}

function boolEnv(name, defaultValue) {
  const value = stringEnv(name);
  if (value === null) return defaultValue;
  return ["1", "true", "yes", "on"].includes(value.toLowerCase());
}

function numberEnv(name, defaultValue) {
  const value = stringEnv(name);
  if (value === null) return defaultValue;
  const parsed = Number.parseInt(value, 10);
  if (!Number.isFinite(parsed) || parsed <= 0) {
    die(`${name} must be a positive integer`);
  }
  return parsed;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isBlockingConsoleError(message) {
  return [
    /content security policy/i,
    /mixed content/i,
    /websocket/i,
    /realtime/i,
    /hocuspocus/i,
  ].some((pattern) => pattern.test(message));
}

function fail(message) {
  throw new Error(message);
}

function die(message) {
  console.error(`error: ${message}`);
  process.exit(1);
}
