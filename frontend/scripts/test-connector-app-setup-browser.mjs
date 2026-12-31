import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

// A person sets up their own provider app from a project's Connections page,
// with every API call answered here. Needs a running frontend.
const origin = process.env.CONNECTION_ENTRY_TEST_URL;
assert(origin, "Set CONNECTION_ENTRY_TEST_URL to this workspace's running frontend.");
const evidence = process.env.CONNECTION_ENTRY_EVIDENCE ?? "/tmp/lodge-connector-app-setup";
await mkdir(evidence, { recursive: true });
const projectId = "11111111-1111-4111-8111-111111111111";
const accountId = "33333333-3333-4333-8333-333333333333";
const spec = {
  connector_type: "slack",
  display_name: "Slack",
  supports_oauth: true,
  config_schema: {
    type: "object",
    required: ["workspace_id"],
    properties: {
      workspace_id: { type: "string", title: "Workspace ID" },
      channel_ids: { type: "array", title: "Channels", items: { type: "string" }, default: [] },
    },
  },
  credentials_schema: { type: "object", properties: {} },
};
let ready = false;
let refused = true;
let invited = false;
const account = {
  id: accountId,
  display_name: "Slack",
  connector_type: "slack",
  status: "configuring",
  is_owner: true,
  resource_config: { workspace_id: "T0EXAMPLE" },
  audience: "projects",
  project_ids: [projectId],
  allowed_actions: ["read"],
  background_enabled: true,
};
const app = () => ({
  secret_namespace: "oauth.slack",
  app_name: "Slack",
  console_url: "https://api.slack.com/apps",
  steps: ["Create an app."],
  status: ready ? "ready_tenant_client" : "needs_client",
  configuration_scope: "tenant",
  connectors: [
    {
      connector_type: "slack",
      display_name: "Slack",
      redirect_uri: "https://lodge.example.test/api/connectors/oauth/slack/callback",
      scopes: ["chat:write"],
      required_apis: [],
    },
  ],
});
const errors = [];
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CONNECTION_ENTRY_CHROMIUM,
});
const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
const page = await context.newPage();
try {
  await context.route(`${origin}/test-provider-refused`, (route) =>
    route.fulfill({
      contentType: "text/html",
      body: `<p>Slack</p><script src="/connector-sign-in.js" data-target="${origin}" data-message='${JSON.stringify(
        refused
          ? { type: "lodge.connector.failed", account_id: accountId, message: "Slack does not recognize the client secret." }
          : { type: "lodge.connector.connected", account_id: accountId },
      )}'></script>`,
    }),
  );
  await context.route(`${origin}/api/**`, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace(/^\/api/, "");
    let body = {};
    if (path === "/auth/me")
      body = { user_id: "user", id: "user", email: "user@example.test", is_admin: false, force_password_change: false };
    else if (path === "/auth/oidc/config") body = { oidc_enabled: false };
    else if (path === "/projects") body = [{ id: projectId, name: "Team", role: "admin", effective_capabilities: [] }];
    else if (path === `/projects/${projectId}`) body = { id: projectId, name: "Team", role: "admin" };
    else if (path === `/projects/${projectId}/entitlements`)
      body = { project_id: projectId, capabilities: ["project.read", "connector.read", "asset.write.content"], role_keys: ["admin"], source: "role" };
    else if (path === "/connectors/login-requests") body = { can_ask: false, incoming: [], outgoing: [] };
    else if (path === "/connectors/types") body = [spec];
    else if (path === "/connectors/oauth/apps") body = { can_configure: true, apps: [app()] };
    else if (path === "/connectors/oauth/slack/tenant-client") {
      ready = true;
      body = app();
    } else if (path === "/connectors/accounts")
      body = {
        accounts: refused ? [] : [account],
        share_hints: [],
        can_share_tenant: true,
        policy: { allow_personal: true, allow_sharing: true, allow_writes: true, allow_background: true },
        supported_actions: { slack: ["read"] },
      };
    else if (path === "/connectors/oauth/slack/start")
      body = { authorize_url: `${origin}/test-provider-refused`, account_id: accountId, callback_origin: origin };
    else if (path === `/connectors/accounts/${accountId}/status`) body = { status: "pending" };
    else if (path === `/connectors/accounts/${accountId}/resources`)
      body = {
        items: [
          { id: "C1", name: "field-notes", kind: "channel", selectable: invited, detail: null },
          { id: "C2", name: "random", kind: "channel", selectable: false, detail: null },
        ],
        cursor: null,
      };
    else if (path === "/i18n/locales")
      body = [{ code: "en", native_name: "English", english_name: "English", rtl: false }];
    else if (path === "/users/me/locale") body = { locale_preference: "en" };
    else if (path === "/connectors" || /broadcast|subscriptions|branches|conversations|notifications|tables|locales|schedules|definitions/.test(path)) body = [];
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  page.setDefaultTimeout(6000);
  page.on("pageerror", (error) => errors.push(error.message));

  await page.goto(`${origin}/projects/${projectId}/connections`);
  await page.getByRole("button", { name: "Connect", exact: true }).first().click();
  await page.getByRole("dialog").getByRole("button", { name: /^Slack/ }).click();
  await page.getByRole("button", { name: "Set up Slack" }).click();
  await page.getByLabel("Client ID", { exact: true }).fill("1.2");
  await page.getByLabel("Client secret", { exact: true }).fill("a".repeat(32));
  await page.getByTestId("oauth-app-save").click();
  // A click on the confirmation, or anywhere outside, must not end the setup.
  const box = await page.getByText("Slack app saved").boundingBox();
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.click(5, 5);
  const signIn = page.getByRole("button", { name: "Connect with Slack" });
  await signIn.click();

  // A refusal comes back to the dialog with its reason, and the keys can be changed.
  await page.getByRole("alert").getByText("Slack does not recognize the client secret.").waitFor();
  await page.screenshot({ path: `${evidence}/refused.png` });
  assert.equal(context.pages().length, 1, "the sign-in window closes itself");
  await page.getByRole("button", { name: "Change the saved Slack app" }).click();
  await page.getByTestId("oauth-app-save").waitFor();
  await page.keyboard.press("Escape");
  if (!(await signIn.isVisible())) await page.getByRole("button", { name: "Connect", exact: true }).first().click();
  refused = false;
  await signIn.click();

  // No workspace ID to type, and a way to unlock a channel.
  const channel = page.getByRole("checkbox", { name: "Sync field-notes" });
  await channel.waitFor();
  assert(await channel.isDisabled());
  assert.equal(await page.getByText("Workspace ID").count(), 0);
  await page.getByText("/invite @Lodge", { exact: true }).waitFor();
  await page.screenshot({ path: `${evidence}/channels.png` });
  invited = true;
  await page.getByRole("button", { name: "Refresh list" }).click();
  await channel.check();
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByText("Connection name").waitFor();
  console.log("PASS");
} catch (error) {
  console.error("URL:", page.url(), "Errors:", errors);
  console.error("Page:", (await page.locator("body").innerText()).slice(0, 600));
  await page.screenshot({ path: `${evidence}/failure.png` });
  throw error;
} finally {
  await browser.close();
}
