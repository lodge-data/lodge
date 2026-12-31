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
  process.env.LODGE_COLLAB_SMOKE_BASE_URL || "http://localhost:5173",
);
const adminEmail =
  stringEnv("LODGE_COLLAB_SMOKE_ADMIN_EMAIL") || "admin@lodge.local";
const adminPassword =
  stringEnv("LODGE_COLLAB_SMOKE_ADMIN_PASSWORD") || "admin";
const configuredSecondaryEmail = stringEnv(
  "LODGE_COLLAB_SMOKE_SECONDARY_EMAIL",
);
const secondaryEmail =
  configuredSecondaryEmail || `collab-smoke-${Date.now()}@lodge.local`;
const secondaryPassword =
  stringEnv("LODGE_COLLAB_SMOKE_SECONDARY_PASSWORD") ||
  `collab-smoke-${randomBytes(16).toString("hex")}`;
const configuredProjectId = stringEnv("LODGE_COLLAB_SMOKE_PROJECT_ID");
const configuredWorkspaceId = stringEnv("LODGE_COLLAB_SMOKE_WORKSPACE_ID");
const headless = boolEnv("LODGE_COLLAB_SMOKE_HEADLESS", true);
const promoteSecondary = boolEnv(
  "LODGE_COLLAB_SMOKE_PROMOTE_SECONDARY",
  !configuredSecondaryEmail,
);
const timeoutMs = numberEnv("LODGE_COLLAB_SMOKE_TIMEOUT_MS", 75_000);
const marker = `lodge-collab-${new Date().toISOString()}-${Math.random()
  .toString(16)
  .slice(2, 8)}`;
const seedText = [
  `Lodge collaboration seed ${marker}`,
  "",
  "This text must be visible to every realtime client before editing starts.",
].join("\n");
const adminMarker = `${marker} admin-tab-edit`;
const peerMarker = `${marker} peer-user-edit`;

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
  const { project, workspace } = await prepareProjectAndWorkspace(adminApi);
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
  const editorUrl = `${baseUrl}/projects/${project.id}/document-workspaces/${workspace.id}/edit`;

  await Promise.all([
    openWorkspace(adminTabA, editorUrl),
    openWorkspace(adminTabB, editorUrl),
    openWorkspace(peerPage, editorUrl),
  ]);

  await Promise.all([
    waitForBodyText(adminTabA, seedText.split("\n")[0]),
    waitForBodyText(adminTabB, seedText.split("\n")[0]),
    waitForBodyText(peerPage, seedText.split("\n")[0]),
  ]);

  await Promise.all([
    waitForPresence(adminTabA, secondaryUser.display_name),
    waitForPresence(peerPage, adminUser.display_name),
  ]);

  await appendText(adminTabA, adminMarker);
  await Promise.all([
    waitForBodyText(adminTabB, adminMarker),
    waitForBodyText(peerPage, adminMarker),
  ]);

  await appendText(peerPage, peerMarker);
  await Promise.all([
    waitForBodyText(adminTabA, peerMarker),
    waitForBodyText(adminTabB, peerMarker),
  ]);

  await save(adminTabA);
  const finalWorkspace = await waitForWorkspaceText(
    adminApi,
    workspace.id,
    (text) =>
      text.includes(seedText.split("\n")[0]) &&
      text.includes(adminMarker) &&
      text.includes(peerMarker),
  );

  await Promise.all([
    reloadAndAssert(adminTabA, [adminMarker, peerMarker]),
    reloadAndAssert(peerPage, [adminMarker, peerMarker]),
  ]);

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
        workspace_id: workspace.id,
        secondary_user_id: secondaryUser.id,
        marker,
        final_text_length: finalWorkspace.materialized_text.length,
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

async function prepareProjectAndWorkspace(apiContext) {
  const project = configuredProjectId
    ? { id: configuredProjectId }
    : await firstOrCreatedProject(apiContext);
  const workspace = configuredWorkspaceId
    ? await apiFetch(
        apiContext,
        "GET",
        `/api/document-workspaces/${configuredWorkspaceId}`,
      )
    : await apiFetch(
        apiContext,
        "POST",
        `/api/projects/${project.id}/document-workspaces`,
        {
          name: `Collab smoke ${new Date().toISOString()}`,
          content_format: "blocknote_json",
          materialized_text: seedText,
          materialized_json: {},
        },
      );

  const seeded = await apiFetch(
    apiContext,
    "PATCH",
    `/api/document-workspaces/${workspace.id}`,
    {
      materialized_text: seedText,
      materialized_json: {},
    },
  );
  return { project: { id: seeded.project_id }, workspace: seeded };
}

async function firstOrCreatedProject(apiContext) {
  const projects = await apiFetch(apiContext, "GET", "/api/projects");
  if (Array.isArray(projects) && projects.length > 0) return projects[0];
  return apiFetch(apiContext, "POST", "/api/projects", {
    name: `Collab smoke ${new Date().toISOString()}`,
    description: "Created by document workspace collaboration smoke test.",
  });
}

async function ensureSecondaryUser(apiContext) {
  const existing = await findUserByEmail(apiContext, secondaryEmail);
  if (existing) return { user: existing, created: false };
  const user = await apiFetch(apiContext, "POST", "/api/admin/users", {
    email: secondaryEmail,
    display_name: "Collaborator",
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
      {
        role: "editor",
      },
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
      {
        role: secondaryMembershipBefore,
      },
    ).catch(() => null);
  }
  if (secondaryUserCreated) {
    const deleted = await tryApiFetch(
      apiContext,
      "DELETE",
      `/api/admin/users/${secondaryUser.id}`,
    );
    if (!deleted) {
      await apiFetch(
        apiContext,
        "PATCH",
        `/api/admin/users/${secondaryUser.id}`,
        {
          is_active: false,
          is_admin: false,
        },
      );
    }
    return;
  }
  if (promoteSecondary && secondaryWasAdmin === false) {
    await apiFetch(
      apiContext,
      "PATCH",
      `/api/admin/users/${secondaryUser.id}`,
      {
        is_admin: false,
      },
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

async function openWorkspace(page, url) {
  await page.goto(url, { waitUntil: "domcontentloaded", timeout: timeoutMs });
  try {
    await page
      .locator('[data-testid="document-workspace-editor"]')
      .waitFor({ timeout: timeoutMs });
    await page
      .locator('[data-realtime-state="saved"]')
      .waitFor({ timeout: timeoutMs });
  } catch (error) {
    const bodyText = await page.locator("body").innerText({ timeout: 5000 });
    fail(
      [
        `workspace did not open in ${page._lodgeLabel}`,
        `requested: ${url}`,
        `current: ${page.url()}`,
        `body: ${bodyText.slice(0, 1000)}`,
        error instanceof Error ? error.message : String(error),
      ].join("\n"),
    );
  }
}

async function appendText(page, text) {
  const editable = page
    .locator(
      '[data-testid="document-workspace-editor"] [contenteditable="true"]',
    )
    .first();
  await editable.waitFor({ timeout: timeoutMs });
  await editable.click();
  await page.keyboard.press(modifierKey("End"));
  await page.keyboard.press("Enter");
  await page.keyboard.type(text, { delay: 5 });
  await waitForBodyText(page, text);
}

async function save(page) {
  const saveButton = page.getByRole("button", { name: /^Save$/ });
  await saveButton.waitFor({ timeout: timeoutMs });
  const canSave = await waitForSaveEnabledOrAlreadySaved(page);
  if (canSave) await saveButton.click();
  await page
    .locator('[data-realtime-state="saved"]')
    .waitFor({ timeout: timeoutMs });
}

async function waitForSaveEnabledOrAlreadySaved(page) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if ((await page.locator('[data-realtime-state="saved"]').count()) > 0) {
      return false;
    }
    const enabled = await page.evaluate(() => {
      const button = Array.from(document.querySelectorAll("button")).find(
        (candidate) => candidate.textContent?.trim() === "Save",
      );
      return Boolean(button && !button.disabled);
    });
    if (enabled) return true;
    await sleep(250);
  }
  fail("Save button did not become enabled and editor did not autosave");
}

async function reloadAndAssert(page, expectedTexts) {
  await page.reload({ waitUntil: "domcontentloaded", timeout: timeoutMs });
  await page
    .locator('[data-testid="document-workspace-editor"]')
    .waitFor({ timeout: timeoutMs });
  await page
    .locator('[data-realtime-state="saved"]')
    .waitFor({ timeout: timeoutMs });
  await Promise.all(expectedTexts.map((text) => waitForBodyText(page, text)));
}

async function waitForPresence(page, peerName) {
  await page.waitForFunction(
    (expected) => {
      const presence = document.querySelector(
        '[data-testid="document-workspace-presence"]',
      );
      return presence?.textContent?.includes(expected) ?? false;
    },
    peerName,
    { timeout: timeoutMs },
  );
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
    if (predicate(lastText)) return workspace;
    await sleep(1000);
  }
  fail(
    `workspace text did not reach expected collaboration state within ${timeoutMs}ms; last length=${lastText.length}`,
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

async function tryApiFetch(apiContext, method, path, data) {
  const response = await apiContext.fetch(path, {
    method,
    data,
    timeout: timeoutMs,
  });
  return response.ok();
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

function normalizeBaseUrl(value) {
  try {
    const url = new URL(value);
    return url.origin;
  } catch {
    die(`LODGE_COLLAB_SMOKE_BASE_URL is not a valid URL: ${value}`);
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
