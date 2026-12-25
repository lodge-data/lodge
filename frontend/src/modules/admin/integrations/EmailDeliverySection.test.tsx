import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const access = vi.hoisted(() => ({ administrator: true }));
vi.mock("@/hooks/useAdminAccess", () => ({
  useAdminCan: () => ({
    can: () => true,
    canOpen: () => true,
    systemAdmin: false,
    administrator: access.administrator,
  }),
}));

// The section has no jsdom in this repo, so the presentational body is pinned
// via static-markup rendering (initial state; effects/handlers do not run),
// and the write path is verified through the api helpers with apiFetch mocked.
const { apiFetchMock } = vi.hoisted(() => ({ apiFetchMock: vi.fn() }));
vi.mock("@/api/client", () => ({ apiFetch: apiFetchMock }));

import { EmailDeliveryPanel } from "./EmailDeliverySection";
import {
  clearMyEmailSenderSecret,
  clearMyEmailIdentity,
  getEmailDeliveryConfig,
  getMyEmailDeliveryConfig,
  getMyEmailSender,
  listMyGmailLogins,
  getMyEmailIdentity,
  RESEND_API_KEY_SECRET,
  RESEND_FROM_ADDRESS_SECRET,
  sendMyTestEmail,
  sendTestEmail,
  setMyEmailSenderSecret,
  setMyEmailIdentity,
  setMyEmailSecret,
  setTenantSecret,
  type EmailDeliveryConfig,
} from "./api";

const SMTP_UNCONFIGURED = {
  usernameConfigured: false,
  usernameLastRotated: null,
  passwordConfigured: false,
  passwordLastRotated: null,
  hostLastRotated: null,
  portLastRotated: null,
  fromAddressLastRotated: null,
};

const NOT_CONFIGURED: EmailDeliveryConfig = {
  apiKeyConfigured: false,
  apiKeyLastRotated: null,
  fromAddressConfigured: false,
  fromAddressLastRotated: null,
  replyToConfigured: false,
  replyToLastRotated: null,
  smtp: SMTP_UNCONFIGURED,
};

const CONFIGURED: EmailDeliveryConfig = {
  apiKeyConfigured: true,
  apiKeyLastRotated: "2026-07-01T12:00:00Z",
  fromAddressConfigured: true,
  fromAddressLastRotated: "2026-07-01T12:05:00Z",
  replyToConfigured: false,
  replyToLastRotated: null,
  smtp: SMTP_UNCONFIGURED,
};

const noop = () => Promise.resolve();

// A no-op api adapter: renderToStaticMarkup never fires handlers, so these are
// only shape stubs for the panel's props.
const stubApi = {
  getConfig: async () => NOT_CONFIGURED,
  setSecret: async () => undefined,
  clearSecret: async () => undefined,
  testSend: async () => ({ delivered: true, provider_message_id: null }),
};

describe("EmailDeliveryPanel", () => {
  it("renders a not-configured tenant with amber status and Save actions", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={NOT_CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
      />,
    );
    expect(html).toContain('data-testid="email-delivery-overall-status"');
    expect(html).toContain("Email delivery is not configured");
    expect(html).toContain("a Resend API key and a verified from address");
    // Each field renders its own not-configured badge and a Save button.
    expect(html).toContain("Not configured");
    expect(html).toContain('data-testid="email-delivery-api-key-save"');
    expect(html).toContain('data-testid="email-delivery-from-address-input"');
    // Nothing to clear when nothing is stored.
    expect(html).not.toContain('data-testid="email-delivery-api-key-clear"');
  });

  it("renders a configured tenant with green status and Update/Clear actions", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
      />,
    );
    expect(html).toContain("Email delivery is configured");
    expect(html).toContain("Configured");
    // Configured fields expose a rotate (Update) + Clear affordance.
    expect(html).toContain('data-testid="email-delivery-api-key-clear"');
    expect(html).toContain('data-testid="email-delivery-from-address-clear"');
    expect(html).toContain(">Update<");
    // Last-set metadata is surfaced from the store (value itself never is).
    expect(html).toContain('data-testid="email-delivery-api-key-last-set"');
  });

  it("renders whatever tenant-targeting selector the parent provides", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={NOT_CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
        selector={
          <p data-testid="email-delivery-tenant-single">Acme Workspace</p>
        }
      />,
    );
    expect(html).toContain('data-testid="email-delivery-tenant-single"');
    expect(html).toContain("Acme Workspace");
  });
});

describe("EmailDeliveryPanel send-test control", () => {
  const buttonTag = (html: string): string =>
    html.match(/<button[^>]*email-delivery-test-send-button[^>]*>/)?.[0] ?? "";

  it("renders the control disabled with a hint when unconfigured", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={NOT_CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
      />,
    );
    expect(html).toContain('data-testid="email-delivery-test-send"');
    expect(html).toContain('data-testid="email-delivery-test-send-button"');
    // Disabled until a key + from address exist, with an actionable hint.
    // (The boolean attribute renders as ``disabled=""``; the className also
    // carries ``disabled:`` variants, so match the attribute exactly.)
    expect(buttonTag(html)).toContain('disabled=""');
    expect(html).toContain('data-testid="email-delivery-test-send-hint"');
    expect(html).not.toContain(
      'data-testid="email-delivery-test-send-confirmation"',
    );
  });

  it("defaults the recipient to the operator email and enables when configured", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
      />,
    );
    // Recipient input pre-filled with the logged-in operator's address.
    expect(html).toContain('value="operator@acme.com"');
    // Enabled (no ``disabled=""`` attribute) and no not-configured hint.
    expect(buttonTag(html)).not.toContain('disabled=""');
    expect(html).not.toContain('data-testid="email-delivery-test-send-hint"');
  });
});

describe("email delivery api helpers (system-admin, tenant by id)", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("POSTs the recipient to the tenant email test-send endpoint", async () => {
    apiFetchMock.mockResolvedValue({
      delivered: true,
      provider_message_id: "resend-msg-1",
    });
    const result = await sendTestEmail("t-1", "operator@acme.com");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/tenants/t-1/email/test-send",
      {
        method: "POST",
        body: JSON.stringify({ to: "operator@acme.com", provider: "resend" }),
      },
    );
    expect(result.delivered).toBe(true);
    expect(result.provider_message_id).toBe("resend-msg-1");
  });

  it("PUTs the Resend API key to the tenant-secrets endpoint (set/rotate)", async () => {
    apiFetchMock.mockResolvedValue(undefined);
    await setTenantSecret("t-1", RESEND_API_KEY_SECRET, "re_live_123");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/tenants/t-1/secrets/resend.api_key",
      { method: "PUT", body: JSON.stringify({ value: "re_live_123" }) },
    );
  });

  it("saves the from address as the resend.from_address tenant secret", async () => {
    apiFetchMock.mockResolvedValue(undefined);
    await setTenantSecret(
      "t-1",
      RESEND_FROM_ADDRESS_SECRET,
      "outreach@acme.com",
    );
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/tenants/t-1/secrets/resend.from_address",
      { method: "PUT", body: JSON.stringify({ value: "outreach@acme.com" }) },
    );
  });

  it("derives configured status from the secrets listing", async () => {
    apiFetchMock.mockResolvedValue([
      {
        id: "s1",
        key: "resend.api_key",
        last_rotated_at: "2026-07-01T12:00:00Z",
      },
      {
        id: "s2",
        key: "resend.from_address",
        last_rotated_at: "2026-07-01T12:05:00Z",
      },
    ]);
    const config = await getEmailDeliveryConfig("t-1");
    expect(apiFetchMock).toHaveBeenCalledWith("/admin/tenants/t-1/secrets", {
      signal: undefined,
    });
    expect(config.apiKeyConfigured).toBe(true);
    expect(config.apiKeyLastRotated).toBe("2026-07-01T12:00:00Z");
    expect(config.fromAddressConfigured).toBe(true);
    // reply-to was not in the listing, so it reads as unset.
    expect(config.replyToConfigured).toBe(false);
    expect(config.replyToLastRotated).toBeNull();
    // No smtp.* rows in the listing → SMTP reads as unconfigured.
    expect(config.smtp.usernameConfigured).toBe(false);
    expect(config.smtp.passwordConfigured).toBe(false);
  });

  it("derives SMTP status from smtp.* rows in the same listing", async () => {
    apiFetchMock.mockResolvedValue([
      {
        id: "s1",
        key: "smtp.username",
        last_rotated_at: "2026-07-02T09:00:00Z",
      },
      {
        id: "s2",
        key: "smtp.password",
        last_rotated_at: "2026-07-02T09:01:00Z",
      },
    ]);
    const config = await getEmailDeliveryConfig("t-1");
    expect(config.smtp.usernameConfigured).toBe(true);
    expect(config.smtp.usernameLastRotated).toBe("2026-07-02T09:00:00Z");
    expect(config.smtp.passwordConfigured).toBe(true);
    // Resend stays unconfigured when only smtp.* rows exist.
    expect(config.apiKeyConfigured).toBe(false);
  });

  it("sends an SMTP test through the provider-aware endpoint", async () => {
    apiFetchMock.mockResolvedValue({
      delivered: true,
      provider_message_id: "<x@lodge>",
    });
    await sendTestEmail("t-1", "operator@acme.com", "smtp");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/tenants/t-1/email/test-send",
      {
        method: "POST",
        body: JSON.stringify({ to: "operator@acme.com", provider: "smtp" }),
      },
    );
  });
});

describe("tenant self-service email api helpers (own tenant, no id)", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("reads own-tenant status from the self-service endpoint", async () => {
    apiFetchMock.mockResolvedValue([
      {
        id: "s1",
        key: "resend.api_key",
        last_rotated_at: "2026-07-05T00:00:00Z",
      },
    ]);
    const config = await getMyEmailDeliveryConfig();
    expect(apiFetchMock).toHaveBeenCalledWith("/admin/email-delivery", {
      signal: undefined,
    });
    expect(config.apiKeyConfigured).toBe(true);
    expect(config.fromAddressConfigured).toBe(false);
  });

  it("PUTs a secret to the self-service endpoint (no tenant id)", async () => {
    apiFetchMock.mockResolvedValue(undefined);
    await setMyEmailSecret(RESEND_API_KEY_SECRET, "re_live_456");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/email-delivery/secrets/resend.api_key",
      { method: "PUT", body: JSON.stringify({ value: "re_live_456" }) },
    );
  });

  it("sends a self-service test through the own-tenant endpoint", async () => {
    apiFetchMock.mockResolvedValue({
      delivered: true,
      provider_message_id: "m2",
    });
    await sendMyTestEmail("me@acme.com");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/admin/email-delivery/test-send",
      {
        method: "POST",
        body: JSON.stringify({ to: "me@acme.com", provider: "resend" }),
      },
    );
  });
});

describe("per-user sender identity api helpers", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("reads the caller's identity", async () => {
    apiFetchMock.mockResolvedValue({
      from_address: "ansel@parish.example",
      reply_to: null,
    });
    const identity = await getMyEmailIdentity();
    expect(apiFetchMock).toHaveBeenCalledWith("/users/me/email-identity", {
      signal: undefined,
    });
    expect(identity.from_address).toBe("ansel@parish.example");
    expect(identity.reply_to).toBeNull();
  });

  it("replaces the caller's identity (send the full state)", async () => {
    apiFetchMock.mockResolvedValue({
      from_address: "ansel@parish.example",
      reply_to: "ansel@parish.example",
    });
    await setMyEmailIdentity({
      from_address: "ansel@parish.example",
      reply_to: "ansel@parish.example",
    });
    expect(apiFetchMock).toHaveBeenCalledWith("/users/me/email-identity", {
      method: "PUT",
      body: JSON.stringify({
        from_address: "ansel@parish.example",
        reply_to: "ansel@parish.example",
      }),
    });
  });

  it("clears the caller's identity", async () => {
    apiFetchMock.mockResolvedValue({ from_address: null, reply_to: null });
    await clearMyEmailIdentity();
    expect(apiFetchMock).toHaveBeenCalledWith("/users/me/email-identity", {
      method: "DELETE",
    });
  });
});

describe("personal email provider api helpers", () => {
  beforeEach(() => {
    apiFetchMock.mockReset();
  });

  it("reads credential presence without requesting plaintext", async () => {
    apiFetchMock.mockResolvedValue({
      provider: "gmail",
      gmail_address: "person@gmail.com",
      gmail_account_id: "login-1",
      ready: true,
    });
    const account = await getMyEmailSender();
    expect(apiFetchMock).toHaveBeenCalledWith("/users/me/email-sender", {
      signal: undefined,
    });
    expect(account.gmail_account_id).toBe("login-1");
  });

  it("lists the caller's own Gmail logins", async () => {
    apiFetchMock.mockResolvedValue({
      logins: [
        {
          id: "login-1",
          display_name: "Gmail",
          status: "active",
          can_send: true,
          project_id: "project-1",
          created_at: "2026-11-01T12:00:00Z",
        },
      ],
    });
    const logins = await listMyGmailLogins();
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/users/me/email-sender/gmail-logins",
      { signal: undefined },
    );
    expect(logins.map((login) => login.id)).toEqual(["login-1"]);
  });

  it("writes and clears only an allowlisted personal secret", async () => {
    apiFetchMock.mockResolvedValue({ resend_api_key_configured: true });
    await setMyEmailSenderSecret("resend.api_key", "re_personal");
    expect(apiFetchMock).toHaveBeenCalledWith(
      "/users/me/email-sender/secrets/resend.api_key",
      {
        method: "PUT",
        body: JSON.stringify({ value: "re_personal" }),
      },
    );

    await clearMyEmailSenderSecret("resend.api_key");
    expect(apiFetchMock).toHaveBeenLastCalledWith(
      "/users/me/email-sender/secrets/resend.api_key",
      { method: "DELETE" },
    );
  });
});

describe("SmtpDeliveryPanel", () => {
  it("renders the SMTP section with username + App Password fields", () => {
    const html = renderToStaticMarkup(
      <EmailDeliveryPanel
        api={stubApi}
        config={NOT_CONFIGURED}
        operatorEmail="operator@acme.com"
        onReload={noop}
      />,
    );
    expect(html).toContain('data-testid="smtp-delivery-overall-status"');
    expect(html).toContain("SMTP delivery is not configured");
    expect(html).toContain('data-testid="smtp-delivery-username-input"');
    expect(html).toContain('data-testid="smtp-delivery-password-input"');
    expect(html).toContain("App Password");
  });
});

describe("EmailDeliveryPanel for a non-administrator", () => {
  it("shows the account's status but no way to change it", () => {
    access.administrator = false;
    try {
      const html = renderToStaticMarkup(
        <EmailDeliveryPanel
          api={stubApi}
          config={CONFIGURED}
          operatorEmail={null}
          onReload={async () => undefined}
          selector={null}
        />,
      );
      expect(html).toContain("Configured");
      expect(html).not.toContain("Update");
      expect(html).not.toContain("Clear");
    } finally {
      access.administrator = true;
    }
  });
});
