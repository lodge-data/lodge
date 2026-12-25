import {
  IconAlertTriangle,
  IconCircleCheck,
  IconLoader2,
  IconMail,
  IconSend,
  IconTrash,
  IconUserCircle,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { formatDateTime } from "@/lib/format";
import {
  clearMyEmailIdentity,
  clearMyEmailSecret,
  clearTenantSecret,
  getEmailDeliveryConfig,
  getMyEmailDeliveryConfig,
  getMyEmailIdentity,
  listAdminTenants,
  RESEND_API_KEY_SECRET,
  RESEND_FROM_ADDRESS_SECRET,
  RESEND_REPLY_TO_SECRET,
  sendMyTestEmail,
  sendTestEmail,
  setMyEmailIdentity,
  setMyEmailSecret,
  setTenantSecret,
  SMTP_FROM_ADDRESS_SECRET,
  SMTP_HOST_SECRET,
  SMTP_PASSWORD_SECRET,
  SMTP_PORT_SECRET,
  SMTP_USERNAME_SECRET,
  type AdminTenant,
  type EmailDeliveryConfig,
  type TestEmailResult,
} from "@/modules/admin/integrations/api";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAuth } from "@/providers/AuthProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";

/** Reject an obviously-malformed address before it reaches the store. The
 *  backend send path validates the shape again at send time; this is a
 *  fast-fail so a typo doesn't get stored. */
function emailShapeError(label: string, value: string): string | null {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value)
    ? null
    : defineSourceText("{value0} must be a valid email address", {
        value0: label,
      });
}

/** The write/verify operations the panel needs, abstracted over the two auth
 *  surfaces: a system admin acting on a tenant by id, or a tenant admin self-
 *  serving their own tenant. (Config loading stays with the parent, which owns
 *  the loading/error state.) The panel is identical either way. */
interface EmailApi {
  setSecret: (key: string, value: string) => Promise<void>;
  clearSecret: (key: string) => Promise<void>;
  testSend: (
    to: string,
    provider: "resend" | "smtp",
  ) => Promise<TestEmailResult>;
}

function adminApi(tenantId: string): EmailApi {
  return {
    setSecret: (key, value) => setTenantSecret(tenantId, key, value),
    clearSecret: (key) => clearTenantSecret(tenantId, key),
    testSend: (to, provider) => sendTestEmail(tenantId, to, provider),
  };
}

// selfApi needs no closure (unlike adminApi, which closes over tenantId), so
// the module functions are the adapter directly.
const selfApi: EmailApi = {
  setSecret: setMyEmailSecret,
  clearSecret: clearMyEmailSecret,
  testSend: sendMyTestEmail,
};

export function EmailDeliverySection() {
  const isSystemAdmin = useIsSystemAdmin();
  return isSystemAdmin ? (
    <SystemAdminEmailDelivery />
  ) : (
    <SelfServiceEmailDelivery />
  );
}

/** System-admin surface: pick any tenant by id and configure its delivery. */
function SystemAdminEmailDelivery() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { user } = useAuth();
  const operatorEmail = user?.email ?? null;
  const [tenants, setTenants] = useState<AdminTenant[]>([]);
  const [tenantId, setTenantId] = useState("");
  const [loaded, setLoaded] = useState<{
    tenantId: string;
    data: EmailDeliveryConfig;
  } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadingTenants, setLoadingTenants] = useState(true);

  useEffect(() => {
    const ac = new AbortController();
    listAdminTenants(ac.signal)
      .then((list) => {
        if (ac.signal.aborted) return;
        setTenants(list);
        // Single-tenant deployments "just work": default to the sole
        // tenant with no selector. Multi-tenant defaults to the first.
        if (list.length > 0) setTenantId((prev) => prev || list[0].id);
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted) return;
        setLoadError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load tenants"),
        );
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoadingTenants(false);
      });
    return () => ac.abort();
  }, []);

  const loadConfig = useCallback(
    async (signal?: AbortSignal) => {
      if (!tenantId) return;
      try {
        const next = await getEmailDeliveryConfig(tenantId, signal);
        if (signal?.aborted) return;
        setLoaded({ tenantId, data: next });
        setLoadError(null);
      } catch (err: unknown) {
        if (signal?.aborted) return;
        setLoadError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load email delivery config"),
        );
      }
    },
    [tenantId],
  );

  useEffect(() => {
    if (!tenantId) return;
    const ac = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch-on-tenant-change pattern; loadConfig is the sole entry point and only sets state after its awaited fetch.
    void loadConfig(ac.signal);
    return () => ac.abort();
  }, [tenantId, loadConfig]);

  const reload = useCallback(async () => {
    await loadConfig();
  }, [loadConfig]);

  // Treat config as ready only when it belongs to the selected tenant, so a
  // tenant switch shows a loading state rather than the previous tenant's
  // status (no synchronous state reset in the effect).
  const config = loaded && loaded.tenantId === tenantId ? loaded.data : null;
  const selectedTenant = tenants.find((t) => t.id === tenantId) ?? null;

  const selector =
    tenants.length > 1 ? (
      <div className="space-y-1.5">
        <label
          className="text-xs font-medium text-muted-foreground"
          htmlFor="email-delivery-tenant"
        >
          {i18nT("Tenant")}
        </label>
        <select
          id="email-delivery-tenant"
          className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/50"
          value={tenantId}
          onChange={(e) => setTenantId(e.target.value)}
          data-testid="email-delivery-tenant-select"
        >
          {tenants.map((t) => (
            <option key={t.id} value={t.id}>
              {t.name}
            </option>
          ))}
        </select>
        <p className="text-caption text-muted-foreground">
          {i18nT(
            "Resend is configured per tenant. Choose which workspace this applies to.",
          )}
        </p>
      </div>
    ) : selectedTenant ? (
      <p
        className="text-xs text-muted-foreground"
        data-testid="email-delivery-tenant-single"
      >
        {i18nRich("Configuring email delivery for <tag0> {value0} </tag0>.", {
          value0: selectedTenant.name,
          tag0: (chunks) => (
            <span className="font-medium text-foreground">{chunks}</span>
          ),
        })}
      </p>
    ) : null;

  return (
    <EmailDeliveryShell>
      {loadError ? (
        <p
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
          data-testid="email-delivery-error"
        >
          {loadError}
        </p>
      ) : loadingTenants ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />
          {i18nRich("Loading…")}
        </p>
      ) : tenants.length === 0 ? (
        <p
          className="text-sm text-muted-foreground"
          data-testid="email-delivery-no-tenants"
        >
          {i18nT(
            "No tenants exist yet. Create a tenant before configuring email delivery.",
          )}
        </p>
      ) : config === null ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />{" "}
          {i18nRich("Loading configuration…")}
        </p>
      ) : (
        <EmailDeliveryPanel
          api={adminApi(tenantId)}
          config={config}
          operatorEmail={operatorEmail}
          onReload={reload}
          selector={selector}
        />
      )}
    </EmailDeliveryShell>
  );
}

/** Tenant self-service surface: a tenant admin configures their own workspace
 *  through the /admin/email-delivery routes (no tenant id, resolved from the
 *  request context). No tenant selector — there is only ever one tenant here. */
function SelfServiceEmailDelivery() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { user } = useAuth();
  const operatorEmail = user?.email ?? null;
  const [config, setConfig] = useState<EmailDeliveryConfig | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const loadConfig = useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await getMyEmailDeliveryConfig(signal);
      if (signal?.aborted) return;
      setConfig(next);
      setLoadError(null);
    } catch (err: unknown) {
      if (signal?.aborted) return;
      setLoadError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load email delivery config"),
      );
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fetch-on-mount pattern; loadConfig only sets state after its awaited fetch.
    void loadConfig(ac.signal);
    return () => ac.abort();
  }, [loadConfig]);

  const reload = useCallback(async () => {
    await loadConfig();
  }, [loadConfig]);

  return (
    <EmailDeliveryShell>
      {loadError ? (
        <p
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
          data-testid="email-delivery-error"
        >
          {loadError}
        </p>
      ) : config === null ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />{" "}
          {i18nRich("Loading configuration…")}
        </p>
      ) : (
        <EmailDeliveryPanel
          api={selfApi}
          config={config}
          operatorEmail={operatorEmail}
          onReload={reload}
          selector={
            <p
              className="text-xs text-muted-foreground"
              data-testid="email-delivery-tenant-single"
            >
              {i18nT("Configuring email delivery for your workspace.")}
            </p>
          }
        />
      )}
    </EmailDeliveryShell>
  );
}

/** Shared page chrome + the per-user sender identity card (which every user
 *  who reaches this page can set, independent of the tenant-level config). */
function EmailDeliveryShell({ children }: { children: React.ReactNode }) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <div className="mx-auto max-w-2xl space-y-5 p-6">
      <div>
        <div className="flex items-center gap-2">
          <IconMail size={20} />
          <h2 className="text-base font-semibold">
            {i18nT("Email delivery (Resend)")}
          </h2>
        </div>
        <p className="mt-2 text-sm text-muted-foreground">
          {i18nRich(
            "Lodge sends transactional and outreach email through <tag0> {value0} </tag0>. Configure the API key and a verified sender here and email operations send without any per-operation setup. The API key is encrypted at rest and never displayed after saving.",
            {
              value0: i18nT("Resend"),
              tag0: (chunks) => (
                <a
                  className="underline"
                  href="https://resend.com"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {chunks}
                </a>
              ),
            },
          )}
        </p>
      </div>

      <Separator />

      {children}

      <Separator />

      <UserEmailIdentitySection />
    </div>
  );
}

interface EmailDeliveryPanelProps {
  api: EmailApi;
  config: EmailDeliveryConfig;
  /** The logged-in operator's email, used to default the test-send
   *  recipient. Null when the auth context has no user. */
  operatorEmail: string | null;
  onReload: () => Promise<void>;
  /** Tenant targeting UI (system-admin selector or a single-tenant label). */
  selector?: React.ReactNode;
}

/** Presentational body: tenant targeting, overall status, and the three
 *  write-only config fields. Exported so it can be rendered from tests
 *  with a fixed config (no data fetching). */
export function EmailDeliveryPanel({
  api,
  config,
  operatorEmail,
  onReload,
  selector,
}: EmailDeliveryPanelProps) {
  const { t: i18nT } = useI18n();
  const configured = config.apiKeyConfigured && config.fromAddressConfigured;

  const missing: string[] = [];
  if (!config.apiKeyConfigured) missing.push("a Resend API key");
  if (!config.fromAddressConfigured) missing.push("a verified from address");

  return (
    <div className="space-y-5">
      {selector}

      <div
        className={
          configured
            ? "flex items-start gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-600"
            : "flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-600"
        }
        data-testid="email-delivery-overall-status"
      >
        {configured ? (
          <IconCircleCheck size={18} className="mt-0.5 shrink-0" />
        ) : (
          <IconAlertTriangle size={18} className="mt-0.5 shrink-0" />
        )}
        <span>
          {configured
            ? i18nT(
                "Email delivery is configured. Email operations for this tenant will send through Resend.",
              )
            : i18nT(
                "Email delivery is not configured. Add {settings} to enable it.",
                { settings: missing.join(` ${i18nT("and")} `) },
              )}
        </span>
      </div>

      <SendTestEmailControl
        api={api}
        configured={configured}
        operatorEmail={operatorEmail}
      />

      <Separator />

      <SecretField
        api={api}
        secretKey={RESEND_API_KEY_SECRET}
        label={defineSourceText("Resend API key")}
        description={defineSourceText(
          "Create a key at resend.com/api-keys. Encrypted at rest and never shown again after saving; to change it, set a new value (rotate).",
        )}
        placeholder={i18nT("re_…")}
        inputType="password"
        configured={config.apiKeyConfigured}
        lastRotated={config.apiKeyLastRotated}
        onChanged={onReload}
        testidPrefix="email-delivery-api-key"
      />

      <Separator />

      <SecretField
        api={api}
        secretKey={RESEND_FROM_ADDRESS_SECRET}
        label={defineSourceText("From address")}
        description={defineSourceText(
          "The verified Resend sender, e.g. outreach@yourdomain.com. The domain must be verified in Resend for delivery to succeed.",
        )}
        placeholder={i18nT("outreach@yourdomain.com")}
        inputType="email"
        configured={config.fromAddressConfigured}
        lastRotated={config.fromAddressLastRotated}
        validate={(value) => emailShapeError("From address", value)}
        onChanged={onReload}
        testidPrefix="email-delivery-from-address"
      />

      <SecretField
        api={api}
        secretKey={RESEND_REPLY_TO_SECRET}
        label={defineSourceText("Reply-to address (optional)")}
        description={defineSourceText(
          "Where replies are routed if it differs from the from address. Leave unset to reply to the from address.",
        )}
        placeholder={i18nT("replies@yourdomain.com")}
        inputType="email"
        configured={config.replyToConfigured}
        lastRotated={config.replyToLastRotated}
        validate={(value) => emailShapeError("Reply-to address", value)}
        onChanged={onReload}
        testidPrefix="email-delivery-reply-to"
      />

      <SmtpDeliveryPanel
        api={api}
        config={config}
        operatorEmail={operatorEmail}
        onReload={onReload}
      />
    </div>
  );
}

interface SmtpDeliveryPanelProps {
  api: EmailApi;
  config: EmailDeliveryConfig;
  operatorEmail: string | null;
  onReload: () => Promise<void>;
}

/** Send AS a plain mailbox over SMTP — for gmail.com, a 16-char App
 *  Password (2-Step Verification on the account; no Google Cloud OAuth
 *  client). Only username + password are required; host/port/from
 *  default to Gmail. Selected on a send with provider "smtp". */
function SmtpDeliveryPanel({
  api,
  config,
  operatorEmail,
  onReload,
}: SmtpDeliveryPanelProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const smtp = config.smtp;
  const configured = smtp.usernameConfigured && smtp.passwordConfigured;
  const missing: string[] = [];
  if (!smtp.usernameConfigured) missing.push("the mailbox address");
  if (!smtp.passwordConfigured) missing.push("the App Password");

  return (
    <div className="space-y-5">
      <Separator />
      <div>
        <div className="flex items-center gap-2">
          <IconMail size={20} />
          <h2 className="text-base font-semibold">
            {i18nT("Email delivery (SMTP / Gmail App Password)")}
          </h2>
        </div>
        <p className="mt-2 text-sm text-muted-foreground">
          {i18nRich(
            "Send as a real mailbox over SMTP. For a personal gmail.com account, turn on 2-Step Verification and generate a 16-character <tag0> {value0} </tag0> — no Google Cloud project or consent screen. Then set <tag1>{value1}</tag1> on the email operation or notification node.",
            {
              value0: i18nT("App Password"),
              tag0: (chunks) => (
                <a
                  className="underline"
                  href="https://myaccount.google.com/apppasswords"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {chunks}
                </a>
              ),
              value1: i18nT('provider: "smtp"'),
              tag1: (chunks) => <code>{chunks}</code>,
            },
          )}
        </p>
      </div>

      <div
        className={
          configured
            ? "flex items-start gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/10 p-3 text-sm text-emerald-600"
            : "flex items-start gap-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-600"
        }
        data-testid="smtp-delivery-overall-status"
      >
        {configured ? (
          <IconCircleCheck size={18} className="mt-0.5 shrink-0" />
        ) : (
          <IconAlertTriangle size={18} className="mt-0.5 shrink-0" />
        )}
        <span>
          {configured
            ? i18nT(
                "SMTP delivery is configured. Email sends with provider 'smtp' will send through this mailbox.",
              )
            : i18nT(
                "SMTP delivery is not configured. Add {settings} to enable it.",
                { settings: missing.join(` ${i18nT("and")} `) },
              )}
        </span>
      </div>

      <SendTestEmailControl
        api={api}
        provider="smtp"
        configured={configured}
        operatorEmail={operatorEmail}
        testidPrefix="smtp-delivery"
      />

      <Separator />

      <SecretField
        api={api}
        secretKey={SMTP_USERNAME_SECRET}
        label={defineSourceText("Mailbox address (SMTP username)")}
        description={defineSourceText(
          "The full email to send as and log in with, e.g. owner@gmail.com.",
        )}
        placeholder={i18nT("owner@gmail.com")}
        inputType="email"
        configured={smtp.usernameConfigured}
        lastRotated={smtp.usernameLastRotated}
        validate={(value) => emailShapeError("Mailbox address", value)}
        onChanged={onReload}
        testidPrefix="smtp-delivery-username"
      />

      <SecretField
        api={api}
        secretKey={SMTP_PASSWORD_SECRET}
        label={defineSourceText("App Password")}
        description={defineSourceText(
          "The 16-character Gmail App Password (spaces are fine). Encrypted at rest and never shown again after saving.",
        )}
        placeholder={i18nT("abcd efgh ijkl mnop")}
        inputType="password"
        configured={smtp.passwordConfigured}
        lastRotated={smtp.passwordLastRotated}
        onChanged={onReload}
        testidPrefix="smtp-delivery-password"
      />

      <details className="rounded-md border border-border bg-muted/10 p-3">
        <summary className="cursor-pointer text-sm font-medium">
          {i18nT("Advanced (non-Gmail relay)")}
        </summary>
        <p className="mt-2 mb-3 text-xs text-muted-foreground">
          {i18nT(
            "Defaults to smtp.gmail.com on port 587 (STARTTLS), sending from the mailbox address above. Override only for a different relay.",
          )}
        </p>
        <div className="space-y-5">
          <SecretField
            api={api}
            secretKey={SMTP_FROM_ADDRESS_SECRET}
            label={defineSourceText("From address (optional)")}
            description={defineSourceText(
              "The visible From if it differs from the mailbox address. Leave unset to send from the mailbox.",
            )}
            placeholder={i18nT("alerts@yourdomain.com")}
            inputType="email"
            configured={smtp.fromAddressLastRotated !== null}
            lastRotated={smtp.fromAddressLastRotated}
            validate={(value) => emailShapeError("From address", value)}
            onChanged={onReload}
            testidPrefix="smtp-delivery-from"
          />
          <SecretField
            api={api}
            secretKey={SMTP_HOST_SECRET}
            label={defineSourceText("SMTP host (optional)")}
            description={defineSourceText("Defaults to smtp.gmail.com.")}
            placeholder={i18nT("smtp.gmail.com")}
            inputType="text"
            configured={smtp.hostLastRotated !== null}
            lastRotated={smtp.hostLastRotated}
            onChanged={onReload}
            testidPrefix="smtp-delivery-host"
          />
          <SecretField
            api={api}
            secretKey={SMTP_PORT_SECRET}
            label={defineSourceText("SMTP port (optional)")}
            description={defineSourceText(
              "Defaults to 587 (STARTTLS). Use 465 for implicit TLS.",
            )}
            placeholder="587"
            inputType="text"
            configured={smtp.portLastRotated !== null}
            lastRotated={smtp.portLastRotated}
            validate={(value) =>
              /^\d{1,5}$/.test(value) &&
              Number(value) >= 1 &&
              Number(value) <= 65535
                ? null
                : "Port must be a number between 1 and 65535"
            }
            onChanged={onReload}
            testidPrefix="smtp-delivery-port"
          />
        </div>
      </details>
    </div>
  );
}

interface SendTestEmailControlProps {
  api: EmailApi;
  configured: boolean;
  operatorEmail: string | null;
  provider?: "resend" | "smtp";
  testidPrefix?: string;
}

/** Verify the tenant's config actually delivers by sending one real test
 *  email, without building an automation. Defaults the recipient to the
 *  logged-in operator so a one-click test lands in the operator's own inbox.
 *  Disabled until the API key and from address are both configured (the send
 *  would only fail with an actionable error otherwise). */
function SendTestEmailControl({
  api,
  configured,
  operatorEmail,
  provider = "resend",
  testidPrefix = "email-delivery",
}: SendTestEmailControlProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [recipient, setRecipient] = useState(operatorEmail ?? "");
  const [sending, setSending] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

  const send = async () => {
    const to = recipient.trim();
    if (!to) {
      toast.error(i18nT("Enter a recipient to send the test to"));
      return;
    }
    setSending(true);
    setSentTo(null);
    try {
      const result = await api.testSend(to, provider);
      setSentTo(to);
      toast.success(
        result.provider_message_id
          ? i18nT("Test email sent (id {value0})", {
              value0: result.provider_message_id,
            })
          : i18nT("Test email sent"),
      );
    } catch (err: unknown) {
      // The backend surfaces the provider's own error message (bad key,
      // unverified domain, missing sender) as the thrown message.
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to send test email"),
      );
    } finally {
      setSending(false);
    }
  };

  return (
    <section
      className="space-y-2 rounded-md border border-border bg-muted/20 p-3"
      data-testid={`${testidPrefix}-test-send`}
    >
      <div className="flex items-center gap-2">
        <IconSend size={16} className="shrink-0 text-muted-foreground" />
        <h3 className="text-sm font-medium">{i18nT("Send test email")}</h3>
      </div>
      <p className="text-xs text-muted-foreground">
        {i18nT(
          "Send a real test email through this config to confirm delivery works. No automation required.",
        )}
      </p>
      <div className="flex items-center gap-2">
        <Input
          id={`${testidPrefix}-test-recipient`}
          type="email"
          value={recipient}
          onChange={(e) => setRecipient(e.target.value)}
          placeholder={i18nT("you@yourdomain.com")}
          autoComplete="off"
          spellCheck={false}
          disabled={!configured || sending}
          maxLength={320}
          data-testid={`${testidPrefix}-test-recipient`}
        />
        <Button
          onClick={() => void send()}
          disabled={!configured || sending || recipient.trim().length === 0}
          data-testid={`${testidPrefix}-test-send-button`}
        >
          {sending ? (
            <>
              <IconLoader2 size={14} className="mr-1.5 animate-spin" />
              {i18nT("Sending…")}
            </>
          ) : (
            i18nT("Send test email")
          )}
        </Button>
      </div>
      {!configured ? (
        <p
          className="text-caption text-muted-foreground"
          data-testid={`${testidPrefix}-test-send-hint`}
        >
          {provider === "smtp"
            ? i18nT(
                "Add the mailbox address and App Password first, then you can send a test.",
              )
            : i18nT(
                "Add a Resend API key and a verified from address first, then you can send a test.",
              )}
        </p>
      ) : sentTo ? (
        <p
          className="flex items-center gap-1 text-caption text-emerald-600"
          data-testid={`${testidPrefix}-test-send-confirmation`}
        >
          <IconCircleCheck size={13} className="shrink-0" />
          {i18nRich("Sent to {value0}", { value0: sentTo })}
        </p>
      ) : null}
    </section>
  );
}

interface SecretFieldProps {
  api: EmailApi;
  secretKey: string;
  label: string;
  description: string;
  placeholder: string;
  inputType: "password" | "email" | "text";
  configured: boolean;
  lastRotated: string | null;
  validate?: (value: string) => string | null;
  onChanged: () => Promise<void>;
  testidPrefix: string;
}

function SecretField({
  api,
  secretKey,
  label,
  description,
  placeholder,
  inputType,
  configured,
  lastRotated,
  validate,
  onChanged,
  testidPrefix,
}: SecretFieldProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // The tenant's sender carries its password-setup links, so changing the
  // account is administrator-only (require_administrator); a
  // tenant.communication.manage holder sees the configuration and can test.
  const canChangeAccount = useAdminCan().administrator;
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);

  const save = async () => {
    const trimmed = value.trim();
    if (!trimmed) {
      toast.error(i18nT("{value0} is required", { value0: label }));
      return;
    }
    const validationError = validate?.(trimmed) ?? null;
    if (validationError) {
      toast.error(validationError);
      return;
    }
    setSaving(true);
    try {
      await api.setSecret(secretKey, trimmed);
      setValue("");
      toast.success(i18nT("{value0} saved", { value0: label }));
      await onChanged();
    } catch (err: unknown) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save {value0}", { value0: label }),
      );
    } finally {
      setSaving(false);
    }
  };

  const clear = async () => {
    setSaving(true);
    try {
      await api.clearSecret(secretKey);
      setValue("");
      toast.success(i18nT("{value0} cleared", { value0: label }));
      await onChanged();
    } catch (err: unknown) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to clear {value0}", { value0: label }),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="space-y-2" data-testid={`${testidPrefix}-field`}>
      <div className="flex items-center justify-between gap-2">
        <label
          className="text-sm font-medium"
          htmlFor={`${testidPrefix}-input`}
        >
          {label}
        </label>
        <span
          className={
            configured
              ? "rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-caption font-medium text-emerald-600"
              : "rounded-full border border-border bg-muted/40 px-2 py-0.5 text-caption font-medium text-muted-foreground"
          }
          data-testid={`${testidPrefix}-status`}
        >
          {configured ? i18nT("Configured") : i18nT("Not configured")}
        </span>
      </div>
      <p className="text-xs text-muted-foreground">{description}</p>
      {configured && lastRotated ? (
        <p
          className="text-caption text-muted-foreground"
          data-testid={`${testidPrefix}-last-set`}
        >
          {i18nRich("Last set {value0}", {
            value0: formatDateTime(lastRotated),
          })}
        </p>
      ) : null}
      {canChangeAccount && (
        <>
          <Input
            id={`${testidPrefix}-input`}
            type={inputType}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder={placeholder}
            autoComplete={inputType === "password" ? "new-password" : "off"}
            spellCheck={false}
            disabled={saving}
            maxLength={4096}
            data-testid={`${testidPrefix}-input`}
          />
          <div className="flex items-center gap-2">
            <Button
              onClick={() => void save()}
              disabled={saving || value.trim().length === 0}
              data-testid={`${testidPrefix}-save`}
            >
              {saving ? (
                <>
                  <IconLoader2 size={14} className="mr-1.5 animate-spin" />
                  {i18nT("Saving…")}
                </>
              ) : configured ? (
                i18nT("Update")
              ) : (
                i18nT("Save")
              )}
            </Button>
            {configured ? (
              <Button
                variant="ghost"
                onClick={() => void clear()}
                disabled={saving}
                data-testid={`${testidPrefix}-clear`}
              >
                <IconTrash size={14} className="mr-1.5" />
                {i18nRich("Clear")}
              </Button>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}

/** Per-user sender identity: the from/reply-to a user's own approved outreach
 *  is delivered from, layered over the tenant default. Not a secret — plain
 *  addresses. Exported so a standalone settings page can render it for users
 *  who never open the admin Integrations page. */
export function UserEmailIdentitySection() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [fromAddress, setFromAddress] = useState("");
  const [replyTo, setReplyTo] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    getMyEmailIdentity(ac.signal)
      .then((identity) => {
        if (ac.signal.aborted) return;
        setFromAddress(identity.from_address ?? "");
        setReplyTo(identity.reply_to ?? "");
        setLoadError(null);
      })
      .catch((err: unknown) => {
        if (ac.signal.aborted) return;
        setLoadError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load sender identity"),
        );
      })
      .finally(() => {
        if (!ac.signal.aborted) setLoading(false);
      });
    return () => ac.abort();
  }, []);

  const save = async () => {
    const from = fromAddress.trim();
    const reply = replyTo.trim();
    if (from) {
      const err = emailShapeError("From address", from);
      if (err) {
        toast.error(err);
        return;
      }
    }
    if (reply) {
      const err = emailShapeError("Reply-to address", reply);
      if (err) {
        toast.error(err);
        return;
      }
    }
    setSaving(true);
    try {
      const saved = await setMyEmailIdentity({
        from_address: from || null,
        reply_to: reply || null,
      });
      setFromAddress(saved.from_address ?? "");
      setReplyTo(saved.reply_to ?? "");
      toast.success(i18nT("Your sender identity was saved"));
    } catch (err: unknown) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to save sender identity"),
      );
    } finally {
      setSaving(false);
    }
  };

  const clear = async () => {
    setSaving(true);
    try {
      await clearMyEmailIdentity();
      setFromAddress("");
      setReplyTo("");
      toast.success(i18nT("Your sender identity was cleared"));
    } catch (err: unknown) {
      toast.error(
        err instanceof Error
          ? err.message
          : i18nT("Failed to clear sender identity"),
      );
    } finally {
      setSaving(false);
    }
  };

  const hasIdentity = fromAddress.trim() !== "" || replyTo.trim() !== "";

  return (
    <section className="space-y-4" data-testid="user-email-identity">
      <div>
        <div className="flex items-center gap-2">
          <IconUserCircle size={20} />
          <h2 className="text-base font-semibold">
            {i18nT("Your sender identity")}
          </h2>
        </div>
        <p className="mt-2 text-sm text-muted-foreground">
          {i18nT(
            "Outreach email you approve is delivered from this address instead of the workspace default, so recipients see it come from you. The workspace API key still authorizes the send; only the from/reply-to are yours. Your from address must be on a domain verified in the workspace's Resend account. Leave blank to send as the workspace default.",
          )}
        </p>
      </div>

      {loadError ? (
        <p
          className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
          data-testid="user-email-identity-error"
        >
          {loadError}
        </p>
      ) : loading ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />
          {i18nRich("Loading…")}
        </p>
      ) : (
        <>
          <div className="space-y-1.5">
            <label
              className="text-sm font-medium"
              htmlFor="user-email-identity-from"
            >
              {i18nT("From address")}
            </label>
            <Input
              id="user-email-identity-from"
              type="email"
              value={fromAddress}
              onChange={(e) => setFromAddress(e.target.value)}
              placeholder={i18nT("you@yourdomain.com")}
              autoComplete="off"
              spellCheck={false}
              disabled={saving}
              maxLength={320}
              data-testid="user-email-identity-from"
            />
          </div>
          <div className="space-y-1.5">
            <label
              className="text-sm font-medium"
              htmlFor="user-email-identity-reply-to"
            >
              {i18nT("Reply-to address (optional)")}
            </label>
            <Input
              id="user-email-identity-reply-to"
              type="email"
              value={replyTo}
              onChange={(e) => setReplyTo(e.target.value)}
              placeholder={i18nT("you@yourdomain.com")}
              autoComplete="off"
              spellCheck={false}
              disabled={saving}
              maxLength={320}
              data-testid="user-email-identity-reply-to"
            />
          </div>
          <div className="flex items-center gap-2">
            <Button
              onClick={() => void save()}
              disabled={saving}
              data-testid="user-email-identity-save"
            >
              {saving ? (
                <>
                  <IconLoader2 size={14} className="mr-1.5 animate-spin" />
                  {i18nT("Saving…")}
                </>
              ) : (
                i18nT("Save")
              )}
            </Button>
            {hasIdentity ? (
              <Button
                variant="ghost"
                onClick={() => void clear()}
                disabled={saving}
                data-testid="user-email-identity-clear"
              >
                <IconTrash size={14} className="mr-1.5" />
                {i18nRich("Clear")}
              </Button>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
}
