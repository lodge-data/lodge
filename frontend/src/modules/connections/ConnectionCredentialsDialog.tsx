import { useMemo, useState } from "react";
import { IconCircleCheck } from "@tabler/icons-react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import type {
  ConnectionTestResult,
  ConnectorCredentialsStatus,
  ConnectorTypeSpec,
} from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { PILL_TONES } from "@/components/ui/pill-tones";
import { Skeleton } from "@/components/ui/skeleton";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  credentialsForm,
  currentScheme,
  missingFields,
  rotationBody,
  type CredentialSecretField,
} from "./connectionCredentialsModel";

const NOTICE = "rounded-lg px-3 py-2";
const NOTICE_WARN = cn(NOTICE, PILL_TONES.warn);

interface Props {
  connectorId: string;
  accountProjectId?: string;
  name: string;
  spec: ConnectorTypeSpec | undefined;
  onClose: () => void;
  /** Called after credentials were saved, whatever the test found. */
  onSaved: () => void;
  /** Opens the connected-accounts manager, for provider sign-in. */
  onManageAccounts: () => void;
}

/** Each connection's sign-in on the Connections page: shows which fields its
 *  type needs, takes new secrets write-only (a saved one is never shown),
 *  then tests the connection and says in plain words whether it works. */
export function ConnectionCredentialsDialog({
  connectorId,
  accountProjectId,
  name,
  spec,
  onClose,
  onSaved,
  onManageAccounts,
}: Props) {
  const { t: i18nT } = useI18n();
  const url = accountProjectId
    ? `/connectors/accounts/${encodeURIComponent(connectorId)}/credentials?project_id=${encodeURIComponent(accountProjectId)}`
    : `/connectors/${encodeURIComponent(connectorId)}/credentials`;
  const {
    data: status,
    error: loadError,
    reload,
  } = usePolledFetch(
    url,
    (signal) => apiFetch<ConnectorCredentialsStatus>(url, { signal }),
    null,
  );

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
        <DialogTitle className="pr-6 leading-snug [overflow-wrap:anywhere]">
          {i18nT("Credentials for {value0}", { value0: name })}
        </DialogTitle>
        {loadError ? (
          <p role="alert" className="text-sm text-destructive">
            {loadError}
          </p>
        ) : !status || !spec ? (
          <div
            role="status"
            aria-label={i18nT("Loading credentials")}
            className="space-y-3"
          >
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-full" />
          </div>
        ) : status.sign_in === "provider" ? (
          <ProviderSignIn
            providerName={spec.display_name}
            onManageAccounts={onManageAccounts}
          />
        ) : status.sign_in === "none" ? (
          <p className="text-sm">
            {i18nT("This source does not need a key or password.")}
          </p>
        ) : (
          <CredentialFields
            url={url}
            spec={spec}
            status={status}
            onReload={reload}
            onSaved={onSaved}
            onClose={onClose}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function ProviderSignIn({
  providerName,
  onManageAccounts,
}: {
  providerName: string;
  onManageAccounts: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="space-y-3 text-sm">
      <p>
        {i18nT(
          "This connection signs in through {value0}. To replace its access, reconnect the account it uses.",
          { value0: providerName },
        )}
      </p>
      <DialogFooter>
        <Button onClick={onManageAccounts}>{i18nT("Manage accounts")}</Button>
      </DialogFooter>
    </div>
  );
}

function CredentialFields({
  url,
  spec,
  status,
  onReload,
  onSaved,
  onClose,
}: {
  url: string;
  spec: ConnectorTypeSpec;
  status: ConnectorCredentialsStatus;
  onReload: () => void;
  onSaved: () => void;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  // What is saved now, with the scheme filled in, so only real edits are sent.
  const initialSettings = useMemo(() => {
    const strings: Record<string, string> = {};
    for (const [key, value] of Object.entries(status.auth_settings))
      if (typeof value === "string") strings[key] = value;
    const scheme = currentScheme(spec, status.auth_settings);
    if (spec.auth && scheme) strings[spec.auth.selector] = scheme;
    return strings;
  }, [spec, status.auth_settings]);
  const [settings, setSettings] =
    useState<Record<string, string>>(initialSettings);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ConnectionTestResult | null>(null);

  const scheme = currentScheme(spec, settings);
  const form = credentialsForm(spec, scheme, status.saved);
  const editable = status.can_edit;
  const selector = form.selector;

  async function save() {
    const missing = missingFields(form, settings, secrets);
    if (missing.length > 0) {
      setError(i18nT("Enter the {value0}.", { value0: missing.join(", ") }));
      return;
    }
    setSaving(true);
    setError(null);
    setResult(null);
    try {
      const saved = await apiFetch<{ connection_test: ConnectionTestResult }>(
        url,
        {
          method: "POST",
          body: JSON.stringify(
            rotationBody(form, initialSettings, settings, secrets),
          ),
        },
      );
      // Secrets leave the page's memory as soon as Lodge has them.
      setSecrets({});
      setResult(saved.connection_test);
      onSaved();
      onReload();
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("Lodge could not save these credentials."),
        ),
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      className="min-w-0 space-y-4 text-sm"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      <DialogDescription>
        {i18nT(
          "Saved keys and passwords are encrypted and never shown again. Type a new value to replace one.",
        )}
      </DialogDescription>
      {status.last_problem && !result ? (
        <p className={NOTICE_WARN}>
          {i18nT("Last problem: {value0}", { value0: status.last_problem })}
        </p>
      ) : null}
      {status.unreadable ? (
        <p className={NOTICE_WARN}>
          {i18nT(
            "The saved credentials can no longer be read. Enter them again.",
          )}
        </p>
      ) : null}
      {!editable ? (
        <p className={cn(NOTICE, PILL_TONES.neutral)}>
          {status.edit_blocked_reason}
        </p>
      ) : null}
      {selector ? (
        <Field label={i18nT("How it signs in")}>
          <select
            className={fieldClass}
            value={scheme ?? ""}
            disabled={!editable || saving}
            onChange={(event) =>
              setSettings((current) => ({
                ...current,
                [selector]: event.target.value,
              }))
            }
          >
            {form.schemeOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </Field>
      ) : null}
      {form.settings.map((item) => (
        <Field
          key={item.key}
          label={
            item.required
              ? item.title
              : i18nT("{value0} (optional)", { value0: item.title })
          }
          help={item.description}
        >
          <input
            className={fieldClass}
            value={settings[item.key] ?? ""}
            disabled={!editable || saving}
            spellCheck={false}
            autoComplete="off"
            onChange={(event) =>
              setSettings((current) => ({
                ...current,
                [item.key]: event.target.value,
              }))
            }
          />
        </Field>
      ))}
      {form.secrets.map((item) => (
        <SecretField
          key={item.key}
          item={item}
          value={secrets[item.key] ?? ""}
          disabled={!editable || saving}
          onChange={(value) =>
            setSecrets((current) => ({ ...current, [item.key]: value }))
          }
        />
      ))}
      {form.secrets.length === 0 && selector ? (
        <p className="text-muted-foreground">
          {i18nT("No key or password is needed for this choice.")}
        </p>
      ) : null}
      {saving ? (
        <p role="status" className="text-muted-foreground">
          {i18nT("Saving and testing the connection…")}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      ) : null}
      {result ? <TestResult result={result} /> : null}
      <DialogFooter>
        <Button type="button" variant="ghost" onClick={onClose}>
          {result?.ok ? i18nT("Done") : i18nT("Cancel")}
        </Button>
        {editable ? (
          <Button type="submit" disabled={saving}>
            {saving ? i18nT("Testing…") : i18nT("Save and test")}
          </Button>
        ) : null}
      </DialogFooter>
    </form>
  );
}

function SecretField({
  item,
  value,
  disabled,
  onChange,
}: {
  item: CredentialSecretField;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Field
      label={
        <span className="flex items-center justify-between gap-2">
          <span>
            {item.required
              ? item.title
              : i18nT("{value0} (optional)", { value0: item.title })}
          </span>
          {item.saved ? (
            <Pill tone="good">{i18nT("Saved")}</Pill>
          ) : item.required ? (
            <Pill tone="danger">{i18nT("Missing")}</Pill>
          ) : (
            <Pill>{i18nT("Not set")}</Pill>
          )}
        </span>
      }
      help={item.description}
    >
      <input
        type="password"
        className={fieldClass}
        value={value}
        disabled={disabled}
        autoComplete="new-password"
        spellCheck={false}
        placeholder={
          item.saved
            ? i18nT("Saved. Type a new value to replace it.")
            : i18nT("Paste the value here")
        }
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

function TestResult({ result }: { result: ConnectionTestResult }) {
  const { t: i18nT } = useI18n();
  if (result.ok)
    return (
      <p
        role="status"
        className={cn(NOTICE, PILL_TONES.good, "flex items-center gap-2")}
      >
        <IconCircleCheck className="size-4 shrink-0" aria-hidden />
        {i18nT("Saved. The connection works.")}
      </p>
    );
  return (
    <div
      role={result.tested ? "alert" : "status"}
      className={cn(
        NOTICE,
        PILL_TONES[result.tested ? "danger" : "neutral"],
        "space-y-1",
      )}
    >
      <p>{result.message ?? i18nT("The connection test failed.")}</p>
      {result.detail ? (
        <details className="text-caption text-muted-foreground">
          <summary className="cursor-pointer">
            {i18nT("Details from the service")}
          </summary>
          <p className="mt-1 [overflow-wrap:anywhere]">{result.detail}</p>
        </details>
      ) : null}
    </div>
  );
}
