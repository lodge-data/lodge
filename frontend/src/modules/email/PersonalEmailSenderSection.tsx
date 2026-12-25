import {
  IconCircleCheck,
  IconLoader2,
  IconMail,
  IconSend,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import {
  clearMyEmailSender,
  clearMyEmailSenderSecret,
  getMyEmailSender,
  listMyGmailLogins,
  setMyEmailSenderSecret,
  testMyEmailSender,
  updateMyEmailSender,
  type PersonalEmailProvider,
  type PersonalEmailSettings,
  type PersonalGmailLogin,
} from "@/modules/admin/integrations/api";
import { connectionAccountHref } from "@/modules/connections/connectionLinks";
import { useAuth } from "@/providers/AuthProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";

const EMPTY: PersonalEmailSettings = {
  provider: null,
  from_address: null,
  reply_to: null,
  gmail_address: null,
  gmail_account_id: null,
  resend_api_key_configured: false,
  resend_api_key_updated_at: null,
  ready: false,
};

const CONNECT_GMAIL_PATH = "/connections/gmail/connect";

/** Where the login's owner allows sending or reconnects: its connection page. */
function gmailLoginHref(login: PersonalGmailLogin): string {
  return login.project_id
    ? connectionAccountHref(login.project_id, login.id)
    : CONNECT_GMAIL_PATH;
}

function validEmail(value: string): boolean {
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value);
}

interface CredentialFieldProps {
  label: string;
  description: ReactNode;
  configured: boolean;
  secretKey: "resend.api_key";
  placeholder: string;
  onUpdated: (settings: PersonalEmailSettings) => void;
}

function CredentialField({
  label,
  description,
  configured,
  secretKey,
  placeholder,
  onUpdated,
}: CredentialFieldProps) {
  const { t: i18nT } = useI18n();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!value.trim()) return;
    setBusy(true);
    try {
      const next = await setMyEmailSenderSecret(secretKey, value.trim());
      setValue("");
      onUpdated(next);
      toast.success(i18nT("{value0} saved", { value0: label }));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to save {value0}", { value0: label }),
      );
    } finally {
      setBusy(false);
    }
  };

  const clear = async () => {
    setBusy(true);
    try {
      onUpdated(await clearMyEmailSenderSecret(secretKey));
      setValue("");
      toast.success(i18nT("{value0} cleared", { value0: label }));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to clear {value0}", { value0: label }),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label
          className="text-sm font-medium"
          htmlFor={`personal-${secretKey}`}
        >
          {label}
        </label>
        <span className="text-xs text-muted-foreground">
          {configured ? i18nT("Configured") : i18nT("Required")}
        </span>
      </div>
      <p className="text-xs text-muted-foreground">{description}</p>
      <div className="flex gap-2">
        <Input
          id={`personal-${secretKey}`}
          type="password"
          value={value}
          onChange={(event) => setValue(event.target.value)}
          placeholder={configured ? i18nT("Enter a replacement") : placeholder}
          autoComplete="new-password"
          disabled={busy}
          data-testid={`personal-${secretKey}-input`}
        />
        <Button
          onClick={() => void save()}
          disabled={busy || !value.trim()}
          data-testid={`personal-${secretKey}-save`}
        >
          {configured ? i18nT("Rotate") : i18nT("Save")}
        </Button>
        {configured ? (
          <Button
            variant="ghost"
            size="icon"
            aria-label={i18nT("Clear {value0}", { value0: label })}
            onClick={() => void clear()}
            disabled={busy}
          >
            <IconTrash className="h-4 w-4" />
          </Button>
        ) : null}
      </div>
    </div>
  );
}

export function PersonalEmailSenderSection() {
  const { t: i18nT } = useI18n();
  const { user } = useAuth();
  const [settings, setSettings] = useState<PersonalEmailSettings>(EMPTY);
  const [provider, setProvider] = useState<PersonalEmailProvider>("resend");
  const [fromAddress, setFromAddress] = useState("");
  const [gmailLoginId, setGmailLoginId] = useState("");
  const [gmailLogins, setGmailLogins] = useState<PersonalGmailLogin[]>([]);
  const [replyTo, setReplyTo] = useState("");
  const [testRecipient, setTestRecipient] = useState(user?.email ?? "");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const accountReady = settings.ready && settings.provider === provider;

  const apply = useCallback(
    (next: PersonalEmailSettings) => {
      setSettings(next);
      setProvider(next.provider ?? "resend");
      setFromAddress(next.from_address ?? "");
      setGmailLoginId(next.gmail_account_id ?? "");
      setReplyTo(next.reply_to ?? "");
    },
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      getMyEmailSender(controller.signal),
      listMyGmailLogins(controller.signal),
    ])
      .then(([next, logins]) => {
        if (controller.signal.aborted) return;
        apply(next);
        setGmailLogins(logins);
        // A first-time Gmail choice starts on a login that can already send.
        if (!next.gmail_account_id) {
          setGmailLoginId(
            (logins.find((login) => login.can_send) ?? logins[0])?.id ?? "",
          );
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          toast.error(
            error instanceof Error
              ? error.message
              : i18nT("Failed to load email settings"),
          );
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [apply, i18nT]);

  const saveSettings = async () => {
    const from = fromAddress.trim();
    const reply = replyTo.trim();
    if (provider === "resend" && (!from || !validEmail(from))) {
      toast.error(i18nT("Enter a valid Resend from address"));
      return;
    }
    if (provider === "gmail" && !gmailLoginId) {
      toast.error(i18nT("Choose the Gmail connection to send from"));
      return;
    }
    if (reply && !validEmail(reply)) {
      toast.error(i18nT("Enter a valid reply-to address"));
      return;
    }
    setBusy(true);
    try {
      apply(
        await updateMyEmailSender({
          provider,
          from_address: from || null,
          gmail_account_id: gmailLoginId || null,
          reply_to: reply || null,
        }),
      );
      toast.success(i18nT("Personal email provider saved"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to save email provider"),
      );
    } finally {
      setBusy(false);
    }
  };

  const sendTest = async () => {
    if (!validEmail(testRecipient.trim())) {
      toast.error(i18nT("Enter a valid test recipient"));
      return;
    }
    setBusy(true);
    try {
      await testMyEmailSender(testRecipient.trim());
      toast.success(i18nT("Test email sent"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Test email failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  const clearAll = async () => {
    setBusy(true);
    try {
      apply(await clearMyEmailSender());
      toast.success(i18nT("Personal email provider cleared"));
    } catch (error) {
      toast.error(
        error instanceof Error
          ? error.message
          : i18nT("Failed to clear email provider"),
      );
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <p className="text-sm text-muted-foreground">
        <IconLoader2 className="mr-1 inline h-4 w-4 animate-spin" />
        {i18nT("Loading email provider…")}
      </p>
    );
  }

  return (
    <div className="space-y-5" data-testid="personal-email-sender">
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <IconMail className="h-5 w-5" />
            <h2 className="text-base font-semibold">
              {i18nT("Your sending account")}
            </h2>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {i18nT(
              "Approved outreach sends through your account. Credentials are encrypted and never displayed after saving.",
            )}
          </p>
        </div>
        <span
          className={
            accountReady ? "text-xs text-emerald-600" : "text-xs text-amber-600"
          }
          data-testid="personal-email-status"
        >
          {accountReady ? (
            <>
              <IconCircleCheck className="mr-1 inline h-4 w-4" />
              {i18nT("Ready")}
            </>
          ) : (
            i18nT("Setup required")
          )}
        </span>
      </div>

      <div className="space-y-1.5">
        <label
          className="text-sm font-medium"
          htmlFor="personal-email-provider"
        >
          {i18nT("Provider")}
        </label>
        <select
          id="personal-email-provider"
          value={provider}
          onChange={(event) =>
            setProvider(event.target.value as PersonalEmailProvider)
          }
          className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
          data-testid="personal-email-provider"
        >
          <option value="resend">{i18nT("Resend")}</option>
          <option value="gmail">{i18nT("Gmail")}</option>
        </select>
      </div>

      {provider === "resend" ? (
        <>
          <CredentialField
            label={defineSourceText("Resend API key")}
            description={defineSourceText("Create a sending key in Resend. The sender domain below must be verified there.")}
            configured={settings.resend_api_key_configured}
            secretKey="resend.api_key"
            placeholder={i18nT("re_…")}
            onUpdated={setSettings}
          />
          <div className="space-y-1.5">
            <label
              className="text-sm font-medium"
              htmlFor="personal-resend-from"
            >
              {i18nT("From address")}
            </label>
            <Input
              id="personal-resend-from"
              type="email"
              value={fromAddress}
              onChange={(event) => setFromAddress(event.target.value)}
              placeholder={i18nT("you@verified-domain.com")}
            />
          </div>
        </>
      ) : (
        <GmailLoginPicker
          logins={gmailLogins}
          selectedId={gmailLoginId}
          onSelect={setGmailLoginId}
          savedId={settings.gmail_account_id}
          savedAddress={settings.gmail_address}
        />
      )}

      <div className="space-y-1.5">
        <label className="text-sm font-medium" htmlFor="personal-reply-to">
          {i18nT("Reply-to address")}
        </label>
        <Input
          id="personal-reply-to"
          type="email"
          value={replyTo}
          onChange={(event) => setReplyTo(event.target.value)}
          placeholder={i18nT("Optional")}
        />
      </div>

      <div className="flex items-center gap-2">
        <Button onClick={() => void saveSettings()} disabled={busy}>
          {i18nT("Save account")}
        </Button>
        {settings.provider ? (
          <Button
            variant="ghost"
            onClick={() => void clearAll()}
            disabled={busy}
          >
            {i18nT("Clear")}
          </Button>
        ) : null}
      </div>

      <Separator />

      <div className="space-y-1.5">
        <label className="text-sm font-medium" htmlFor="personal-email-test">
          {i18nT("Test recipient")}
        </label>
        <div className="flex gap-2">
          <Input
            id="personal-email-test"
            type="email"
            value={testRecipient}
            onChange={(event) => setTestRecipient(event.target.value)}
          />
          <Button
            variant="outline"
            onClick={() => void sendTest()}
            disabled={busy || !accountReady}
          >
            <IconSend className="mr-1.5 h-4 w-4" />
            {i18nT("Send test")}
          </Button>
        </div>
      </div>
    </div>
  );
}

export function GmailLoginPicker({
  logins,
  selectedId,
  onSelect,
  savedId,
  savedAddress,
}: {
  logins: PersonalGmailLogin[];
  selectedId: string;
  onSelect: (id: string) => void;
  savedId: string | null;
  savedAddress: string | null;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  const selected = logins.find((login) => login.id === selectedId) ?? null;
  // An active login that cannot send lacks the send grant; any other needs a reconnect.
  const missingSendGrant = selected?.status === "active";

  if (logins.length === 0) {
    return (
      <div
        className="space-y-2 rounded-md border border-dashed p-3"
        data-testid="personal-gmail-none"
      >
        <p className="text-sm">
          {i18nT(
            "Connect your Gmail account first. Mail then goes out through Gmail as you, with no password stored in Lodge.",
          )}
        </p>
        <Button asChild variant="outline" size="sm">
          <Link to={CONNECT_GMAIL_PATH}>{i18nT("Connect Gmail")}</Link>
        </Button>
      </div>
    );
  }

  const describe = (login: PersonalGmailLogin): string => {
    const connected = i18nT("connected {value0}", {
      value0: formatDateTime(login.created_at, { dateStyle: "medium" }),
    });
    const mailbox =
      login.id === savedId && savedAddress ? savedAddress : login.display_name;
    return `${mailbox} (${connected})`;
  };

  return (
    <div className="space-y-1.5">
      <label className="text-sm font-medium" htmlFor="personal-gmail-login">
        {i18nT("Send from")}
      </label>
      <select
        id="personal-gmail-login"
        value={selectedId}
        onChange={(event) => onSelect(event.target.value)}
        className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
        data-testid="personal-gmail-login"
      >
        {logins.map((login) => (
          <option key={login.id} value={login.id}>
            {describe(login)}
          </option>
        ))}
      </select>
      {selected && !selected.can_send ? (
        <div
          className="flex items-center justify-between gap-3 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
          data-testid="personal-gmail-needs-send"
        >
          <span>
            {missingSendGrant
              ? i18nT(
                  "This connection can read mail but is not allowed to send. Allow sending on it, then come back.",
                )
              : i18nT(
                  "This connection needs to be reconnected before it can send.",
                )}
          </span>
          <Button asChild variant="outline" size="sm">
            <Link to={gmailLoginHref(selected)}>
              {missingSendGrant
                ? i18nT("Allow sending")
                : i18nT("Reconnect")}
            </Link>
          </Button>
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          {selected && selected.id === savedId && savedAddress
            ? i18nT("Sends as {value0} through Gmail.", { value0: savedAddress })
            : i18nT(
                "Mail goes out through Gmail as this account. Save to confirm the address.",
              )}
        </p>
      )}
      <Link
        to={CONNECT_GMAIL_PATH}
        className="text-xs text-muted-foreground underline"
      >
        {i18nT("Connect another Gmail account")}
      </Link>
    </div>
  );
}
