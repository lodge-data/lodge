import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const origin = process.env.CONNECTION_ENTRY_TEST_URL;
assert(
  origin,
  "Set CONNECTION_ENTRY_TEST_URL to this workspace's running frontend.",
);
const evidence =
  process.env.CONNECTION_ENTRY_EVIDENCE ?? "/tmp/lodge-connection-entry";
await mkdir(evidence, { recursive: true });
const projectId = "11111111-1111-4111-8111-111111111111";
const otherProjectId = "22222222-2222-4222-8222-222222222222";
const accountId = "33333333-3333-4333-8333-333333333333";
const projects = [{ id: projectId, name: "Accounting", role: "editor" }];
const spec = {
  connector_type: "quickbooks",
  display_name: "QuickBooks Online",
  supports_oauth: true,
  config_schema: {
    type: "object",
    properties: {
      entities: {
        type: "array",
        title: "Record types",
        items: { type: "string", enum: ["Account", "Vendor"] },
      },
    },
  },
  credentials_schema: { type: "object", properties: {} },
};
const access = {
  audience: "personal",
  project_ids: [],
  allowed_actions: ["read"],
  background_enabled: false,
};
const account = {
  id: accountId,
  display_name: "Books",
  connector_type: "quickbooks",
  status: "active",
  is_owner: true,
  resource_config: {},
  ...access,
};
let supportEmail = null;
let signedIn = true;
let emptyProjects = false;
let projectError = false;
let failDelete = false;
let unready = false;
let deletes = 0;
let starts = 0;
let accounts = [
  account,
  {
    ...account,
    id: "other-provider",
    display_name: "Mail",
    connector_type: "gmail",
  },
];
const errors = [];
const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext();
  await context.route(`${origin}/test-provider-consent`, async (route) => {
    await route.fulfill({
      contentType: "text/html",
      body: `<button onclick='window.opener.postMessage({type:"lodge.connector.connected",account_id:"${accountId}"},location.origin)'>Approve company</button>`,
    });
  });
  await context.route("**/api/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, "");
    let body = {};
    let status = 200;
    if (path === "/auth/me") {
      status = signedIn ? 200 : 401;
      body = signedIn
        ? {
            id: "user",
            email: "user@example.test",
            is_admin: false,
            force_password_change: false,
          }
        : { detail: "Sign in" };
    } else if (path === "/auth/login") {
      signedIn = true;
      body = { id: "user", email: "user@example.test", is_admin: false };
    } else if (path === "/auth/oidc/config") body = { oidc_enabled: false };
    else if (path === "/projects") {
      status = projectError ? 503 : 200;
      body = projectError
        ? { detail: "Projects unavailable" }
        : emptyProjects
          ? []
          : projects;
    } else if (path === "/connectors/types") body = [spec];
    else if (path === "/connectors/oauth/apps")
      body = {
        can_configure: false,
        apps: [
          {
            app_name: "Intuit",
            status: unready ? "needs_client" : "ready_deployment_client",
            connectors: [spec],
          },
        ],
      };
    else if (path === "/connectors/accounts")
      body = {
        accounts,
        can_share_tenant: false,
        policy: {
          allow_personal: true,
          allow_sharing: true,
          allow_writes: true,
          allow_background: true,
        },
        supported_actions: { quickbooks: ["read"] },
      };
    else if (path === "/connectors/oauth/quickbooks/start") {
      starts++;
      const input = request.postDataJSON();
      assert.equal(input.project_id, projectId);
      assert.equal(input.next, `/connections/quickbooks/connect/${projectId}`);
      assert.deepEqual(input.access, access);
      accounts = [{ ...account, status: "configuring" }];
      body = {
        authorize_url: `${origin}/test-provider-consent`,
        account_id: accountId,
        callback_origin: origin,
      };
    } else if (path === `/connectors/accounts/${accountId}/status`)
      body = { status: "configuring" };
    else if (
      path === `/connectors/accounts/${accountId}` &&
      request.method() === "DELETE"
    ) {
      assert.equal(url.searchParams.get("project_id"), projectId);
      deletes++;
      status = failDelete ? 503 : 200;
      body = failDelete ? { detail: "Disconnect unavailable" } : {};
      if (!failDelete)
        accounts = accounts.map((item) =>
          item.id === accountId ? { ...item, status: "revoked" } : item,
        );
    } else if (path === "/connectors" && request.method() === "POST") {
      const input = request.postDataJSON();
      assert.equal(input.project_id, projectId);
      assert.equal(input.account_id, accountId);
      assert.equal(input.connector_type, "quickbooks");
      accounts = [{ ...account, status: "active" }];
      body = { id: "saved-connector", ...input };
    } else if (path === "/i18n/locales")
      body = [
        {
          code: "en",
          native_name: "English",
          english_name: "English",
          rtl: false,
        },
      ];
    else if (path === "/users/me/locale") body = { locale_preference: "en" };
    else if (path === "/branding") body = { support_email: supportEmail };
    else if (path.includes("subscriptions") || path.includes("branches") || path.includes("conversations") || path.includes("notifications") || path.includes("tables") || path === "/locales") body = [];
    await route.fulfill({
      status,
      contentType: "application/json",
      body: JSON.stringify(body),
    });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on("pageerror", (error) => errors.push(error.message));
  const entry = (action, id = "") =>
    `${origin}/connections/quickbooks/${action}${id ? `/${id}` : ""}`;

  await page.goto(entry("disconnect"));
  await page.getByRole("combobox", { name: "Project" }).selectOption(projectId);
  await page.getByRole("dialog", { name: "Connected accounts" }).waitFor();
  assert.equal(
    deletes,
    0,
    "Opening the disconnect URL must not revoke anything.",
  );
  assert.equal(
    await page.getByRole("cell", { name: "Mail", exact: false }).count(),
    0,
  );
  await page.getByRole("button", { name: "Disconnect", exact: true }).click();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  assert.equal(deletes, 0, "Cancellation must not revoke anything.");
  failDelete = true;
  await page.getByRole("button", { name: "Disconnect", exact: true }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Disconnect", exact: true })
    .click();
  await page
    .getByRole("alert")
    .filter({ hasText: "Disconnect unavailable" })
    .waitFor();
  failDelete = false;
  await page.getByRole("button", { name: "Disconnect", exact: true }).click();
  await page
    .getByRole("alertdialog")
    .getByRole("button", { name: "Disconnect", exact: true })
    .click();
  await page.getByText("Disconnected", { exact: true }).waitFor();
  await page.screenshot({ path: `${evidence}/disconnected.png` });
  await page
    .getByRole("button", { name: "Connect account", exact: true })
    .click();
  const signIn = page.getByRole("button", {
    name: "Sign in with QuickBooks Online",
    exact: true,
  });
  await signIn.waitFor();
  const popupReady = page.waitForEvent("popup");
  await signIn.click();
  const popup = await popupReady;
  await popup.getByRole("button", { name: "Approve company" }).click();
  await page.getByText("Record types", { exact: true }).waitFor();
  await page.getByLabel("Account", { exact: true }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page
    .getByRole("status")
    .filter({ hasText: "Account connected." })
    .waitFor();
  assert.equal(starts, 1);
  await page.screenshot({ path: `${evidence}/connected.png` });

  await page.goto(entry("disconnect", otherProjectId));
  await page
    .getByRole("alert")
    .filter({ hasText: "This project is unavailable" })
    .waitFor();
  assert.equal(await page.getByRole("dialog").count(), 0);
  emptyProjects = true;
  await page.goto(entry("connect"));
  await page
    .getByText("Create a project in Lodge before connecting an account.")
    .waitFor();
  emptyProjects = false;
  projectError = true;
  await page.goto(entry("connect"));
  await page
    .getByRole("alert")
    .filter({ hasText: "Projects unavailable" })
    .waitFor();
  projectError = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await page.getByRole("combobox", { name: "Project" }).waitFor();
  unready = true;
  accounts = [];
  await page.getByRole("combobox", { name: "Project" }).selectOption(projectId);
  await page
    .getByRole("alert")
    .filter({ hasText: "Ask your organization administrator" })
    .waitFor();
  assert(await signIn.isDisabled());
  unready = false;
  signedIn = false;
  await page.goto(entry("disconnect", projectId));
  await page.locator('input[type="email"]').fill("user@example.test");
  await page.locator('input[type="password"]').fill("test-password");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("dialog", { name: "Connected accounts" }).waitFor();
  assert.equal(page.url(), entry("disconnect", projectId));
  await page.goto(`${origin}/settings/notifications`);
  await page.getByRole("button", { name: "User menu", exact: true }).click();
  const support = page.getByRole("menuitem", { name: "Contact support", exact: true });
  await support.waitFor();
  assert.equal(await support.getAttribute("href"), "mailto:mark%40joinlodge.com");
  await page.screenshot({ path: `${evidence}/support-default.png` });
  await page.keyboard.press("Escape");
  supportEmail = "help@organization.example";
  await page.evaluate(() => {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("lodge.publicBranding")) localStorage.removeItem(key);
    }
  });
  await page.reload();
  await page.getByRole("button", { name: "User menu", exact: true }).click();
  await support.waitFor();
  assert.equal(await support.getAttribute("href"), "mailto:help%40organization.example");
  await page.screenshot({ path: `${evidence}/support-organization.png` });
  assert.deepEqual(errors, []);
  console.log(
    "PASS: connect walkthrough, provider isolation, confirmed disconnect, cancellation, retry, inaccessible/empty projects, missing provider setup, login return, default and organization support links, and console.",
  );
  console.log(`Screenshots: ${evidence}`);
} catch (error) {
  const page = browser.contexts()[0]?.pages()[0];
  if (page) {
    console.error(
      "URL:",
      page.url(),
      "Page:",
      await page.locator("body").innerText(),
      "Errors:",
      errors,
    );
    await page.screenshot({ path: `${evidence}/failure.png` });
  }
  throw error;
} finally {
  await browser.close();
}
