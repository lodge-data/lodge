import { IconLoader2, IconSettings } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { extractErrorMessage } from "@/api/response";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  fetchOAuthApps,
  findOAuthApp,
  isOAuthAppReady,
  oauthAppStatusLabel,
  type OAuthAppSetup,
} from "@/modules/admin/connectors/connectorSetup/oauthAppsApi";
import { OAuthAppWalkthrough } from "@/modules/admin/connectors/connectorSetup/OAuthAppWalkthrough";

/** Each provider's OAuth app for this tenant, with a Configure action that
 *  opens the same walkthrough the connector dialog uses. `?setup=<connector
 *  type>` opens it directly, which is where the authorize route sends an
 *  administrator who tried to connect too early. */
export function ConnectorAppsSection() {
  const { t: i18nT } = useI18n();
  const [searchParams] = useSearchParams();
  const [apps, setApps] = useState<OAuthAppSetup[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState<OAuthAppSetup | null>(null);
  const requestedSetup = searchParams.get("setup");

  useEffect(() => {
    const controller = new AbortController();
    fetchOAuthApps(null, controller.signal)
      .then((read) => {
        setApps(read.apps);
        const requested = requestedSetup
          ? findOAuthApp(read.apps, requestedSetup)
          : null;
        if (requested && !isOAuthAppReady(requested)) setEditing(requested);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setLoadError(
          extractErrorMessage(
            err,
            defineSourceText("Failed to load connector sign-in"),
          ),
        );
      });
    return () => controller.abort();
  }, [requestedSetup]);

  return (
    <div className="mx-auto max-w-3xl space-y-3 p-6">
      <p className="text-sm text-muted-foreground">
        {i18nT(
          apps?.some((app) => app.configuration_scope === "platform")
            ? defineSourceText(
                "Shared provider apps for all organisations. Each person connects their own account.",
              )
            : defineSourceText(
                "Organisation-specific provider apps. Leave these unchanged to use Lodge’s shared sign-in.",
              ),
        )}
      </p>
      {loadError ? (
        <p className="rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
          {loadError}
        </p>
      ) : apps === null ? (
        <p className="text-sm text-muted-foreground">
          <IconLoader2 className="mr-1 inline animate-spin" size={14} />
          {i18nT("Loading…")}
        </p>
      ) : (
        <table className="w-full text-sm" data-testid="connector-apps-table">
          <thead className="text-left text-xs text-muted-foreground">
            <tr className="border-b border-border">
              <th className="py-1.5 pr-3 font-medium">{i18nT("App")}</th>
              <th className="py-1.5 pr-3 font-medium">{i18nT("Used by")}</th>
              <th className="py-1.5 pr-3 font-medium">{i18nT("Status")}</th>
              <th className="py-1.5" aria-label={i18nT("Actions")} />
            </tr>
          </thead>
          <tbody>
            {apps.map((app) => (
              <tr
                key={app.secret_namespace}
                className="border-b border-border"
                data-app={app.secret_namespace}
              >
                <td className="py-1.5 pr-3 font-medium">{app.app_name}</td>
                <td className="py-1.5 pr-3 text-muted-foreground">
                  {app.connectors.map((c) => c.display_name).join(", ")}
                </td>
                <td
                  className={`py-1.5 pr-3 ${
                    isOAuthAppReady(app) ? "text-foreground" : "text-amber-600"
                  }`}
                >
                  {oauthAppStatusLabel(app.status, i18nT)}
                </td>
                <td className="py-1.5 text-right">
                  <CompactIconButton
                    label={i18nT("Configure the {value0} app", {
                      value0: app.app_name,
                    })}
                    onClick={() => setEditing(app)}
                  >
                    <IconSettings className="h-3.5 w-3.5" />
                  </CompactIconButton>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {editing ? (
        <OAuthAppWalkthrough
          app={editing}
          connectorType={editing.connectors[0].connector_type}
          projectId={null}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            setEditing(null);
            setApps(
              (current) =>
                current?.map((app) =>
                  app.secret_namespace === saved.secret_namespace ? saved : app,
                ) ?? current,
            );
          }}
        />
      ) : null}
    </div>
  );
}
