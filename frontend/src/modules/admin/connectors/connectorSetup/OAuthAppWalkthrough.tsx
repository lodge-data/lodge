/**
 * Guided setup for a tenant's own connector OAuth app (Google, Microsoft,
 * Notion). Everything provider-specific comes from the backend's setup data,
 * so a new OAuth provider needs no change here.
 */

import { useState } from "react";
import { toast } from "sonner";
import { IconExternalLink } from "@tabler/icons-react";
import { extractErrorMessage } from "@/api/response";
import { Input } from "@/components/ui/input";
import {
  ConfigurationFieldLabel,
  ConfigurationWalkthrough,
} from "@/components/workbench/ConfigurationWalkthrough";
import { defineSourceText, useI18n } from "@/lib/i18n";
import { CopyableCode } from "@/modules/admin/adminUxControls";
import {
  oauthAppRequirements,
  saveOAuthClient,
  type OAuthAppSetup,
} from "./oauthAppsApi";

/** The provider checklist: console link, steps, and the exact values to
 *  register. Shown in the walkthrough and to users who must ask an admin. */
export function OAuthAppInstructions({ app }: { app: OAuthAppSetup }) {
  const { t: i18nT } = useI18n();
  const { scopes, apis } = oauthAppRequirements(app);
  return (
    <div
      className="min-w-0 space-y-3 text-xs [overflow-wrap:anywhere]"
      data-testid="oauth-app-instructions"
    >
      <a
        href={app.console_url}
        target="_blank"
        rel="noopener noreferrer"
        className="inline-flex items-center gap-1 text-primary hover:underline"
      >
        {i18nT("Open the {value0} console", { value0: app.app_name })}
        <IconExternalLink className="h-3 w-3" />
      </a>
      <ol className="list-decimal space-y-1 pl-5 text-foreground">
        {app.steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      <section>
        <h4 className="mb-1 font-medium text-foreground">
          {i18nT("Redirect URIs")}
        </h4>
        {app.connectors.map((c) => (
          <div
            key={c.connector_type}
            className="flex min-w-0 flex-col items-start gap-1 py-1"
          >
            <span className="text-muted-foreground">{c.display_name}</span>
            <CopyableCode
              className="max-w-full"
              value={c.redirect_uri}
              label={c.display_name}
            />
          </div>
        ))}
      </section>
      {apis.length > 0 ? (
        <section>
          <h4 className="mb-1 font-medium text-foreground">
            {i18nT("APIs to enable")}
          </h4>
          <p className="text-muted-foreground">{apis.join(", ")}</p>
        </section>
      ) : null}
      {scopes.length > 0 ? (
        <section>
          <h4 className="mb-1 font-medium text-foreground">
            {i18nT("Scopes")}
          </h4>
          {scopes.map((scope) => (
            <div key={scope} className="py-0.5">
              <CopyableCode className="max-w-full" value={scope} />
            </div>
          ))}
        </section>
      ) : null}
    </div>
  );
}

export function OAuthAppWalkthrough({
  app,
  connectorType,
  projectId,
  onClose,
  onSaved,
}: {
  app: OAuthAppSetup;
  /** Any connector that uses this app; the save is keyed by connector type. */
  connectorType: string;
  /** The project whose tenant is being configured, or null for the
   *  caller's own tenant. */
  projectId: string | null;
  onClose: () => void;
  onSaved: (app: OAuthAppSetup) => void;
}) {
  const { t: i18nT } = useI18n();
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [appSlug, setAppSlug] = useState("");
  const [signingSecret, setSigningSecret] = useState("");
  const [environment, setEnvironment] = useState<"production" | "sandbox">(
    "production",
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const credentialsReady = Boolean(
    clientId.trim() &&
    clientSecret.trim() &&
    (connectorType !== "github" || appSlug.trim()),
  );
  const platformSetup = app.configuration_scope === "platform";
  const connectorNames = app.connectors.map((c) => c.display_name).join(", ");

  const submit = async () => {
    if (!credentialsReady || busy) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await saveOAuthClient(
        connectorType,
        {
          project_id: platformSetup ? null : projectId,
          client_id: clientId.trim(),
          client_secret: clientSecret.trim(),
          ...(connectorType === "github" ? { app_slug: appSlug.trim() } : {}),
          ...(connectorType === "slack" && signingSecret.trim()
            ? { signing_secret: signingSecret.trim() }
            : {}),
          ...(connectorType === "quickbooks" ? { environment } : {}),
        },
        platformSetup ? "platform" : "tenant",
      );
      setClientSecret("");
      setSigningSecret("");
      toast.success(i18nT("{value0} app saved", { value0: app.app_name }));
      onSaved(saved);
    } catch (err) {
      setError(extractErrorMessage(err, i18nT("Save failed")));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ConfigurationWalkthrough
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={i18nT("Set up the {value0} app", { value0: app.app_name })}
      steps={[i18nT("Client ID and secret")]}
      step={0}
      busy={busy}
      error={error}
      canContinue={credentialsReady}
      onBack={onClose}
      onContinue={() => void submit()}
      onSubmit={() => void submit()}
      submitLabel={i18nT("Save")}
      submitTestId="oauth-app-save"
    >
      <div className="space-y-4">
        <div className="space-y-3">
          <p className="text-sm text-foreground">
            {i18nT(
              platformSetup
                ? defineSourceText(
                    "Set up Lodge’s shared app in {value0} once. People in every organisation can then sign in to connect their own {value1} accounts.",
                  )
                : defineSourceText(
                    "Create an OAuth app in {value0} so people in your organisation can connect {value1}. Lodge never sees their passwords.",
                  ),
              { value0: app.app_name, value1: connectorNames },
            )}
          </p>
          <OAuthAppInstructions app={app} />
        </div>
        <fieldset disabled={busy} className="space-y-4 text-sm">
          <p className="text-foreground">
            {i18nT(
              "Paste the client ID and client secret from the app you created.",
            )}
          </p>
          <label className="block space-y-1">
            <ConfigurationFieldLabel
              label={i18nT("Client ID")}
              help={i18nT("Shown on the app's credentials page.")}
            />
            <Input
              aria-label={i18nT("Client ID")}
              value={clientId}
              onChange={(e) => setClientId(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              data-testid="oauth-app-client-id"
            />
          </label>
          {connectorType === "github" && (
            <label className="block space-y-1">
              <ConfigurationFieldLabel
                label={i18nT("GitHub App name")}
                help={i18nT("The name in github.com/apps/your-app-name.")}
              />
              <Input
                aria-label={i18nT("GitHub App name")}
                value={appSlug}
                onChange={(event) => setAppSlug(event.target.value)}
                autoComplete="off"
                spellCheck={false}
              />
            </label>
          )}
          {connectorType === "quickbooks" && (
            <label className="block space-y-1">
              <ConfigurationFieldLabel
                label={i18nT("QuickBooks environment")}
                help={i18nT(
                  "Choose Sandbox only when saving Intuit Development keys for a Sandbox company.",
                )}
              />
              <select
                aria-label={i18nT("QuickBooks environment")}
                value={environment}
                onChange={(event) =>
                  setEnvironment(
                    event.target.value === "sandbox" ? "sandbox" : "production",
                  )
                }
                className="flex h-9 w-full rounded-md border border-input bg-background px-3 py-1 text-sm shadow-xs focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                data-testid="oauth-app-environment"
              >
                <option value="production">{i18nT("Production")}</option>
                <option value="sandbox">
                  {i18nT("Sandbox (Intuit Developer)")}
                </option>
              </select>
            </label>
          )}
          <label className="block space-y-1">
            <ConfigurationFieldLabel
              label={i18nT("Client secret")}
              help={i18nT(
                "Stored encrypted and never shown again. To change it, save a new one.",
              )}
            />
            <Input
              aria-label={i18nT("Client secret")}
              type="password"
              value={clientSecret}
              onChange={(e) => setClientSecret(e.target.value)}
              autoComplete="new-password"
              data-testid="oauth-app-client-secret"
            />
          </label>
          {connectorType === "slack" && (
            <label className="block space-y-1">
              <ConfigurationFieldLabel
                label={i18nT("Signing secret (optional)")}
                help={i18nT(
                  "Lets people press buttons and fill in forms on Lodge's Slack messages. Saving without it turns that off.",
                )}
              />
              <Input
                aria-label={i18nT("Signing secret (optional)")}
                type="password"
                value={signingSecret}
                onChange={(event) => setSigningSecret(event.target.value)}
                autoComplete="new-password"
              />
            </label>
          )}
        </fieldset>
        <p className="text-xs text-muted-foreground">
          {platformSetup
            ? i18nT(
                "Applies to all organisations using Lodge’s shared app. Existing organisation-specific apps keep their own settings.",
              )
            : app.status === "ready_tenant_client" ||
                app.status === "half_configured"
              ? i18nT(
                  "Everyone in your organisation. Replaces the app saved before.",
                )
              : i18nT("Everyone in your organisation.")}
        </p>
      </div>
    </ConfigurationWalkthrough>
  );
}
