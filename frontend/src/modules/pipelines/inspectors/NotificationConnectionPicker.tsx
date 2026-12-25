import { useI18n } from "@/lib/i18n";
import { useProjectConnections } from "@/modules/connections/useProjectConnections";
import { notificationConnectionType } from "./notificationConnection";

/** Picks the connection a notification step sends through (see
 *  `notificationConnectionType`); disabled where the destination needs none. */
export function NotificationConnectionPicker({
  projectId,
  value,
  onChange,
  formValue,
}: {
  projectId: string;
  value: unknown;
  onChange: (next: unknown) => void;
  formValue: Record<string, unknown>;
}) {
  const { t: i18nT } = useI18n();
  const { data, error } = useProjectConnections(projectId);
  const connectorType = notificationConnectionType(formValue);
  const options = (data?.connections ?? []).filter(
    (row) => row.connector_type === connectorType && row.status === "active",
  );
  const loading = data === null && error === null;
  const appName = connectorType ? (data?.typeNames[connectorType] ?? connectorType) : "";
  return (
    <div className="space-y-1">
      <select
        aria-label={i18nT("Connection")}
        className="h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 text-sm"
        value={typeof value === "string" ? value : ""}
        disabled={!connectorType || loading || error !== null}
        onChange={(event) => onChange(event.target.value || undefined)}
      >
        <option value="">
          {!connectorType
            ? i18nT("Not used by this destination")
            : loading
              ? i18nT("Loading…")
              : i18nT("Choose a connection")}
        </option>
        {options.map((row) => (
          <option key={row.id} value={row.id}>
            {row.display_name}
          </option>
        ))}
      </select>
      {error !== null ? (
        <p role="alert" className="text-caption text-destructive">
          {i18nT("Could not load this project's connections.")}
        </p>
      ) : connectorType && !loading && options.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          {i18nT("Connect {app} in this project's connectors first.", { app: appName })}
        </p>
      ) : null}
    </div>
  );
}
