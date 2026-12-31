#!/usr/bin/env node

import { randomBytes } from "node:crypto";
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
  process.env.LODGE_TRANSFORM_COLLAB_SMOKE_BASE_URL ||
    "http://localhost:5173",
);
const adminEmail =
  stringEnv("LODGE_TRANSFORM_COLLAB_SMOKE_ADMIN_EMAIL") ||
  "admin@lodge.local";
const adminPassword =
  stringEnv("LODGE_TRANSFORM_COLLAB_SMOKE_ADMIN_PASSWORD") || "admin";
const configuredSecondaryEmail = stringEnv(
  "LODGE_TRANSFORM_COLLAB_SMOKE_SECONDARY_EMAIL",
);
const secondaryEmail =
  configuredSecondaryEmail ||
  `transform-collab-smoke-${Date.now()}@lodge.local`;
const secondaryPassword =
  stringEnv("LODGE_TRANSFORM_COLLAB_SMOKE_SECONDARY_PASSWORD") ||
  `transform-collab-smoke-${randomBytes(16).toString("hex")}`;
const configuredProjectId = stringEnv(
  "LODGE_TRANSFORM_COLLAB_SMOKE_PROJECT_ID",
);
const configuredTransformId = stringEnv(
  "LODGE_TRANSFORM_COLLAB_SMOKE_TRANSFORM_ID",
);
const headless = boolEnv("LODGE_TRANSFORM_COLLAB_SMOKE_HEADLESS", true);
const promoteSecondary = boolEnv(
  "LODGE_TRANSFORM_COLLAB_SMOKE_PROMOTE_SECONDARY",
  !configuredSecondaryEmail,
);
const timeoutMs = numberEnv(
  "LODGE_TRANSFORM_COLLAB_SMOKE_TIMEOUT_MS",
  75_000,
);
const marker = `lodge-transform-collab-${new Date().toISOString()}-${Math.random()
  .toString(16)
  .slice(2, 8)}`;
const seedSource = [`-- ${marker}`, "SELECT 1 AS n"].join("\n");
const adminMarker = `-- ${marker} admin-tab-edit`;
const peerMarker = `-- ${marker} peer-user-edit`;

const browser = await chromium.launch({ headless });
const contexts = [];
let adminApi;
let secondaryApi;
let smokeProjectId = null;
let secondaryUser = null;
let secondaryUserCreated = false;
let secondaryWasAdmin = null;
let secondaryMembershipBefore = undefined;

try {
  adminApi = await loginApi(adminEmail, adminPassword);
  const adminUser = await apiFetch(adminApi, "GET", "/api/auth/me");
  const { project, transform } = await prepareProjectAndTransform(adminApi);
  const baselineVersion = await createBaselineVersion(
    adminApi,
    transform.id,
    marker,
  );
  smokeProjectId = project.id;
  const secondary = await ensureSecondaryUser(adminApi);
  secondaryUser = secondary.user;
  secondaryUserCreated = secondary.created;
  secondaryWasAdmin = secondaryUser.is_admin;
  if (promoteSecondary) {
    secondaryUser = await ensureSecondaryCanCrossTenantSmoke(
      adminApi,
      secondaryUser,
    );
  }
  secondaryMembershipBefore = await ensureProjectEditor(
    adminApi,
    project.id,
    secondaryUser.id,
  );
  secondaryApi = await loginApi(secondaryEmail, secondaryPassword);

  const adminContext = await browser.newContext({
    ignoreHTTPSErrors: true,
    storageState: await adminApi.storageState(),
  });
  const secondaryContext = await browser.newContext({
    ignoreHTTPSErrors: true,
    storageState: await secondaryApi.storageState(),
  });
  contexts.push(adminContext, secondaryContext);

  const adminTabA = await newInstrumentedPage(adminContext, "admin-tab-a");
  const adminTabB = await newInstrumentedPage(adminContext, "admin-tab-b");
  const peerPage = await newInstrumentedPage(secondaryContext, "peer-user");
  const editorUrl = `${baseUrl}/projects/${project.id}/transforms/${transform.id}/edit`;

  await Promise.all([
    openTransform(adminTabA, editorUrl),
    openTransform(adminTabB, editorUrl),
    openTransform(peerPage, editorUrl),
  ]);

  await Promise.all([
    waitForBodyText(adminTabA, marker),
    waitForBodyText(adminTabB, marker),
    waitForBodyText(peerPage, marker),
  ]);

  await Promise.all([
    waitForPresence(adminTabA, secondaryUser.display_name),
    waitForPresence(peerPage, adminUser.display_name),
  ]);

  await assertRealtimeReconnect(adminTabA);

  await appendSource(adminTabA, adminMarker);
  await Promise.all([
    waitForBodyText(adminTabB, adminMarker),
    waitForBodyText(peerPage, adminMarker),
  ]);

  await appendSource(peerPage, peerMarker);
  await Promise.all([
    waitForBodyText(adminTabA, peerMarker),
    waitForBodyText(adminTabB, peerMarker),
  ]);

  await save(adminTabA);
  const finalTransform = await waitForTransformSource(
    adminApi,
    transform.id,
    (source) =>
      countExactLines(source, `-- ${marker}`) === 1 &&
      source.includes(marker) &&
      source.includes(adminMarker) &&
      source.includes(peerMarker),
  );

  await Promise.all([
    reloadAndAssert(adminTabA, [adminMarker, peerMarker]),
    reloadAndAssert(peerPage, [adminMarker, peerMarker]),
  ]);

  const savedEditVersion = await waitForVersionWithSource(
    adminApi,
    transform.id,
    (source) => source.includes(adminMarker) && source.includes(peerMarker),
  );
  const versionsBeforeCheckpoint = await apiFetch(
    adminApi,
    "GET",
    `/api/transforms/${transform.id}/versions`,
  );
  const checkpointVersion = await checkpointThroughUi(
    adminTabA,
    adminApi,
    transform.id,
    new Set(versionsBeforeCheckpoint.map((version) => version.id)),
  );
  await assertDiffThroughUi(adminTabA, savedEditVersion.version_number);
  await restoreThroughUi(adminTabA, baselineVersion.version_number, [
    adminMarker,
    peerMarker,
  ]);
  const runResult = await runThroughUi(adminTabA);

  const blockingErrors = collectBlockingErrors([
    adminTabA,
    adminTabB,
    peerPage,
  ]);
  if (blockingErrors.length > 0) {
    fail(blockingErrors.join("\n"));
  }

  console.log(
    JSON.stringify(
      {
        ok: true,
        base_url: baseUrl,
        project_id: project.id,
        transform_id: transform.id,
        secondary_user_id: secondaryUser.id,
        marker,
        final_source_length: finalTransform.source_code.length,
        baseline_version: baselineVersion.version_number,
        saved_edit_version: savedEditVersion.version_number,
        checkpoint_version: checkpointVersion.version_number,
        run_row_count: runResult.rowCount,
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
  await Promise.all(contexts.map((context) => context.close()));
  await browser.close();
  if (adminApi && secondaryUser) {
    await cleanupSecondaryUser(adminApi).catch((error) => {
      console.error(
        `warning: failed to clean up secondary smoke user: ${
          error instanceof Error ? error.message : String(error)
        }`,
      );
    });
  }
  await adminApi?.dispose();
  await secondaryApi?.dispose();
}

async function loginApi(email, password) {
  const api = await request.newContext({
    baseURL: baseUrl,
    ignoreHTTPSErrors: true,
  });
  try {
    await apiFetch(api, "POST", "/api/auth/login", { email, password });
    return api;
  } catch (error) {
    await api.dispose();
    throw error;
  }
}

async function prepareProjectAndTransform(apiContext) {
  const project = configuredProjectId
    ? { id: configuredProjectId }
    : await firstOrCreatedProject(apiContext);
  const transform = configuredTransformId
    ? await apiFetch(
        apiContext,
        "GET",
        `/api/transforms/${configuredTransformId}`,
      )
    : await apiFetch(apiContext, "POST", "/api/transforms", {
        project_id: project.id,
        display_name: `Transform collab smoke ${new Date().toISOString()}`,
        description: "Created by transform source collaboration smoke test.",
        kind: "sql",
        source_code: seedSource,
        inputs: [],
      });

  const seeded = await apiFetch(
    apiContext,
    "PATCH",
    `/api/transforms/${transform.id}`,
    {
      source_code: seedSource,
    },
  );
  return { project: { id: seeded.project_id }, transform: seeded };
}

async function createBaselineVersion(apiContext, transformId, marker) {
  return apiFetch(
    apiContext,
    "POST",
    `/api/transforms/${transformId}/versions`,
    {
      label: `smoke-baseline:${marker}`,
    },
  );
}

async function firstOrCreatedProject(apiContext) {
  const projects = await apiFetch(apiContext, "GET", "/api/projects");
  if (Array.isArray(projects) && projects.length > 0) return projects[0];
  return apiFetch(apiContext, "POST", "/api/projects", {
    name: `Transform collab smoke ${new Date().toISOString()}`,
    description: "Created by transform source collaboration smoke test.",
  });
}

async function ensureSecondaryUser(apiContext) {
  const existing = await findUserByEmail(apiContext, secondaryEmail);
  if (existing) return { user: existing, created: false };
  const user = await apiFetch(apiContext, "POST", "/api/admin/users", {
    email: secondaryEmail,
    display_name: "Transform collaborator",
    password: secondaryPassword,
  });
  return { user, created: true };
}

async function ensureSecondaryCanCrossTenantSmoke(apiContext, user) {
  if (user.is_admin) return user;
  return apiFetch(apiContext, "PATCH", `/api/admin/users/${user.id}`, {
    is_admin: true,
  });
}

async function findUserByEmail(apiContext, email) {
  const response = await apiFetch(
    apiContext,
    "GET",
    `/api/admin/users?search=${encodeURIComponent(email)}`,
  );
  const users = Array.isArray(response.users) ? response.users : [];
  return users.find((user) => user.email === email) || null;
}

async function ensureProjectEditor(apiContext, projectId, userId) {
  const members = await apiFetch(
    apiContext,
    "GET",
    `/api/projects/${projectId}/members`,
  );
  const existing = members.members.find((member) => member.user_id === userId);
  if (existing?.role === "editor" || existing?.role === "admin") {
    return existing.role;
  }
  if (existing) {
    await apiFetch(
      apiContext,
      "PATCH",
      `/api/projects/${projectId}/members/${userId}`,
      { role: "editor" },
    );
    return existing.role;
  }
  await apiFetch(apiContext, "POST", `/api/projects/${projectId}/members`, {
    user_id: userId,
    role: "editor",
  });
  return null;
}

async function cleanupSecondaryUser(apiContext) {
  if (!secondaryUser) return;
  if (smokeProjectId && secondaryMembershipBefore === null) {
    await apiFetch(
      apiContext,
      "DELETE",
      `/api/projects/${smokeProjectId}/members/${secondaryUser.id}`,
    ).catch(() => null);
  } else if (
    smokeProjectId &&
    typeof secondaryMembershipBefore === "string" &&
    secondaryMembershipBefore !== "editor" &&
    secondaryMembershipBefore !== "admin"
  ) {
    await apiFetch(
      apiContext,
      "PATCH",
      `/api/projects/${smokeProjectId}/members/${secondaryUser.id}`,
      { role: secondaryMembershipBefore },
    ).catch(() => null);
  }
  if (secondaryUserCreated) {
    await apiFetch(
      apiContext,
      "PATCH",
      `/api/admin/users/${secondaryUser.id}`,
      { is_active: false, is_admin: false },
    );
    return;
  }
  if (promoteSecondary && secondaryWasAdmin === false) {
    await apiFetch(
      apiContext,
      "PATCH",
      `/api/admin/users/${secondaryUser.id}`,
      { is_admin: false },
    );
  }
}

async function newInstrumentedPage(context, label) {
  const page = await context.newPage();
  page._lodgeLabel = label;
  page._lodgeConsoleErrors = [];
  page._lodgePageErrors = [];
  page.on("console", (message) => {
    if (message.type() === "error") {
      page._lodgeConsoleErrors.push(message.text());
    }
  });
  page.on("pageerror", (error) => {
    page._lodgePageErrors.push(error.message);
  });
  return page;
}

async function openTransform(page, url) {
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: timeoutMs });
  try {
    await page
      .locator('[data-testid="source-code-editor"] .cm-content')
      .waitFor({ timeout: timeoutMs });
    await page
      .getByTestId("transform-realtime-status")
      .filter({ hasText: "saved" })
      .waitFor({ timeout: timeoutMs });
  } catch (error) {
    const bodyText = await page.locator("body").innerText({ timeout: 5000 });
    fail(
      [
        `transform editor did not open in ${page._lodgeLabel}`,
        `requested: ${url}`,
        `current: ${page.url()}`,
        `body: ${bodyText.slice(0, 1000)}`,
        error instanceof Error ? error.message : String(error),
      ].join("\n"),
    );
  }
}

async function appendSource(page, text) {
  const editable = page
    .locator('[data-testid="source-code-editor"] .cm-content')
    .first();
  await editable.waitFor({ timeout: timeoutMs });
  await editable.click();
  await page.keyboard.press(modifierKey("End"));
  await page.keyboard.press("Enter");
  await page.keyboard.type(text, { delay: 5 });
  await waitForBodyText(page, text);
}

async function save(page) {
  const saveButton = page.getByTestId("save-transform-source-btn");
  await saveButton.waitFor({ timeout: timeoutMs });
  const canSave = await waitForSaveEnabledOrAlreadySaved(page);
  if (canSave) await saveButton.click();
  await page
    .getByTestId("transform-realtime-status")
    .filter({ hasText: "saved" })
    .waitFor({ timeout: timeoutMs });
}

async function assertRealtimeReconnect(page) {
  await page.context().setOffline(true);
  await page
    .getByTestId("transform-realtime-status")
    .filter({ hasText: "offline" })
    .waitFor({ timeout: timeoutMs });
  await page.context().setOffline(false);
  await page
    .getByTestId("transform-realtime-status")
    .filter({ hasText: "saved" })
    .waitFor({ timeout: timeoutMs });
}

async function checkpointThroughUi(
  page,
  apiContext,
  transformId,
  existingVersionIds,
) {
  const button = page.getByTestId("checkpoint-transform-source-btn");
  await button.waitFor({ timeout: timeoutMs });
  await button.click();
  return waitForTransformVersion(
    apiContext,
    transformId,
    (version) =>
      version.label === "manual" && !existingVersionIds.has(version.id),
  );
}

async function assertDiffThroughUi(page, versionNumber) {
  await page.getByTestId("tab-versions").click();
  await page
    .getByTestId("version-history-list")
    .waitFor({ timeout: timeoutMs });
  await page.getByTestId(`version-compare-${versionNumber}`).click();
  await page.getByTestId("version-diff-dialog").waitFor({ timeout: timeoutMs });
  await page
    .getByTestId("version-diff-scalar-source_code")
    .waitFor({ timeout: timeoutMs });
  await page
    .getByTestId("version-diff-dialog")
    .getByRole("button", { name: "Close" })
    .first()
    .click();
  await page
    .getByTestId("version-diff-dialog")
    .waitFor({ state: "hidden", timeout: timeoutMs });
}

async function restoreThroughUi(page, versionNumber, removedTexts) {
  await page
    .getByTestId(`version-row-${versionNumber}`)
    .locator("button")
    .first()
    .click();
  await page
    .getByTestId("version-detail-dialog")
    .waitFor({ timeout: timeoutMs });
  await page.getByTestId("version-restore-confirm").click();
  await page
    .getByTestId("version-detail-dialog")
    .waitFor({ state: "hidden", timeout: timeoutMs });
  await page.getByTestId("tab-editor").click();
  await waitForEditorText(page, (text) => {
    return (
      text.includes("SELECT 1 AS n") &&
      removedTexts.every((removed) => !text.includes(removed))
    );
  });
}

async function runThroughUi(page) {
  const button = page.getByTestId("run-transform-btn");
  await button.waitFor({ timeout: timeoutMs });
  await button.click();
  const success = page.getByTestId("run-success");
  await success.waitFor({ timeout: timeoutMs });
  const message = await success.innerText();
  const match = message.match(/Materialized\s+(\d+)\s+rows/i);
  if (!match) fail(`run success message did not include row count: ${message}`);
  const rowCount = Number.parseInt(match[1], 10);
  if (rowCount !== 1)
    fail(`expected transform run row_count=1, got ${rowCount}`);
  return { rowCount, message };
}

async function waitForSaveEnabledOrAlreadySaved(page) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const status = await page
      .getByTestId("transform-realtime-status")
      .innerText();
    if (status.trim() === "saved") return false;
    if (await page.getByTestId("save-transform-source-btn").isEnabled()) {
      return true;
    }
    await sleep(250);
  }
  fail("Save button did not become enabled and transform did not autosave");
}

async function reloadAndAssert(page, expectedTexts) {
  await page.reload({ waitUntil: "domcontentloaded", timeout: timeoutMs });
  await page
    .locator('[data-testid="source-code-editor"] .cm-content')
    .waitFor({ timeout: timeoutMs });
  await page
    .getByTestId("transform-realtime-status")
    .filter({ hasText: "saved" })
    .waitFor({ timeout: timeoutMs });
  await Promise.all(expectedTexts.map((text) => waitForBodyText(page, text)));
}

async function waitForEditorText(page, predicate) {
  await page.waitForFunction(
    () =>
      Boolean(
        document.querySelector(
          '[data-testid="source-code-editor"] .cm-content',
        ),
      ),
    null,
    { timeout: timeoutMs },
  );
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const text = await page
      .locator('[data-testid="source-code-editor"] .cm-content')
      .innerText();
    if (predicate(text)) return text;
    await sleep(250);
  }
  const text = await page
    .locator('[data-testid="source-code-editor"] .cm-content')
    .innerText()
    .catch(() => "");
  fail(`editor text did not reach expected state; current text: ${text}`);
}

async function waitForPresence(page, peerName) {
  await page.waitForFunction(
    (expected) => {
      const presence = document.querySelector(
        '[data-testid="transform-realtime-presence"]',
      );
      return presence?.textContent?.includes(expected) ?? false;
    },
    peerName,
    { timeout: timeoutMs },
  );
}

async function waitForTransformVersion(apiContext, transformId, predicate) {
  const started = Date.now();
  let lastVersions = [];
  while (Date.now() - started < timeoutMs) {
    lastVersions = await apiFetch(
      apiContext,
      "GET",
      `/api/transforms/${transformId}/versions`,
    );
    const match = lastVersions.find(predicate);
    if (match) return match;
    await sleep(500);
  }
  fail(
    `transform versions did not reach expected state within ${timeoutMs}ms; ` +
      `last versions=${JSON.stringify(lastVersions)}`,
  );
}

async function waitForVersionWithSource(apiContext, transformId, predicate) {
  const started = Date.now();
  let lastVersions = [];
  while (Date.now() - started < timeoutMs) {
    lastVersions = await apiFetch(
      apiContext,
      "GET",
      `/api/transforms/${transformId}/versions`,
    );
    for (const version of lastVersions) {
      const detail = await apiFetch(
        apiContext,
        "GET",
        `/api/transforms/${transformId}/versions/${version.id}`,
      );
      const source = String(detail.snapshot?.source_code || "");
      if (predicate(source, detail)) return version;
    }
    await sleep(500);
  }
  fail(
    `transform versions did not include expected source within ${timeoutMs}ms; ` +
      `last versions=${JSON.stringify(lastVersions)}`,
  );
}

async function waitForBodyText(page, text) {
  await page.waitForFunction(
    (expected) => document.body.innerText.includes(expected),
    text,
    { timeout: timeoutMs },
  );
}

async function waitForTransformSource(apiContext, transformId, predicate) {
  const started = Date.now();
  let lastSource = "";
  while (Date.now() - started < timeoutMs) {
    const transform = await apiFetch(
      apiContext,
      "GET",
      `/api/transforms/${transformId}`,
    );
    lastSource = transform.source_code || "";
    if (predicate(lastSource)) return transform;
    await sleep(1000);
  }
  fail(
    `transform source did not reach expected collaboration state within ${timeoutMs}ms; last length=${lastSource.length}`,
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

function collectBlockingErrors(pages) {
  return pages.flatMap((page) => {
    const pageErrors = page._lodgePageErrors.map(
      (message) => `${page._lodgeLabel} page error: ${message}`,
    );
    const consoleErrors = page._lodgeConsoleErrors
      .filter(isBlockingConsoleError)
      .map((message) => `${page._lodgeLabel} console error: ${message}`);
    return [...pageErrors, ...consoleErrors];
  });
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

function modifierKey(key) {
  return process.platform === "darwin" ? `Meta+${key}` : `Control+${key}`;
}

function countExactLines(source, expectedLine) {
  return source.split(/\r?\n/).filter((line) => line === expectedLine).length;
}

function normalizeBaseUrl(value) {
  try {
    const url = new URL(value);
    return url.origin;
  } catch {
    die(
      `LODGE_TRANSFORM_COLLAB_SMOKE_BASE_URL is not a valid URL: ${value}`,
    );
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

function fail(message) {
  throw new Error(message);
}

function die(message) {
  console.error(`error: ${message}`);
  process.exit(1);
}
