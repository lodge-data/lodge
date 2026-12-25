import { useMemo } from "react";
import { useI18n } from "@/lib/i18n";
import { ConnectorWriteFields } from "./ConnectorWriteFields";
import { templateForOperation } from "./connectorWriteFieldsModel";
import { useProjectConnections } from "./useProjectConnections";
import { WRITE_OPERATION_LABELS } from "./writeOperations";

/** Picks where a provider write goes: the connection, the record type that
 *  connection's app can write, and the operation. Every writable app comes
 *  from the connector catalog's `write_record_types`, so a newly registered
 *  writer appears here without a provider-specific form. Shared by object
 *  actions and the pipeline "Write to a connected app" step. Object actions
 *  pass `inputNames` to also fill the record's fields from their inputs. */
export function ConnectorWriteTarget({
  projectId,
  config,
  setConfig,
  inputNames,
}: {
  projectId: string;
  config: Record<string, unknown>;
  setConfig: (key: string, value: unknown) => void;
  inputNames?: string[];
}) {
  const { t: i18nT } = useI18n();
  const { data, error } = useProjectConnections(projectId);
  const loading = data === null && error === null;
  const types = useMemo(
    () => (data?.types ?? []).filter((spec) => spec.write_record_types.length > 0),
    [data],
  );
  const connections = useMemo(() => {
    const writable = new Set(types.map((spec) => spec.connector_type));
    return (data?.connections ?? []).filter(
      (row) => writable.has(row.connector_type) && row.status === "active",
    );
  }, [data, types]);
  const appName = data?.typeNames ?? {};

  const spec = types.find((item) => item.connector_type === config.connector_type);
  const recordTypes = spec?.write_record_types ?? [];
  const recordType = recordTypes.find((item) => item.name === config.record_type);
  // Record fields belong to one record type and operation; a stale field
  // would be refused by the provider, so changing either drops what no
  // longer applies.
  function clearTemplate() {
    if (config.record_template !== undefined) setConfig("record_template", undefined);
  }

  function chooseConnection(connectionId: string) {
    const connection = connections.find((item) => item.id === connectionId);
    setConfig("connector_id", connection?.id);
    if (connection?.connector_type === config.connector_type) return;
    setConfig("connector_type", connection?.connector_type);
    setConfig("record_type", undefined);
    setConfig("operation", undefined);
    clearTemplate();
  }

  function chooseRecordType(name: string) {
    setConfig("record_type", name || undefined);
    clearTemplate();
    const next = recordTypes.find((item) => item.name === name);
    if (next && typeof config.operation === "string" && !next.operations.includes(config.operation))
      setConfig("operation", undefined);
  }

  function chooseOperation(operation: string) {
    setConfig("operation", operation || undefined);
    if (config.record_template === undefined) return;
    setConfig(
      "record_template",
      templateForOperation(
        config.record_template as Record<string, unknown>,
        recordType?.fields ?? [],
        operation,
      ),
    );
  }

  return (
    <div className="min-w-0 space-y-3">
      <label className="block text-xs">
        {i18nT("Connection")}
        <select
          aria-label={i18nT("Connection")}
          className="h-8 w-full min-w-0 rounded border border-input bg-background px-2"
          value={typeof config.connector_id === "string" ? config.connector_id : ""}
          disabled={loading || error !== null}
          onChange={(event) => chooseConnection(event.target.value)}
        >
          <option value="">{loading ? i18nT("Loading…") : i18nT("Choose a connection")}</option>
          {connections.map((connection) => (
            <option key={connection.id} value={connection.id}>
              {`${connection.display_name} (${appName[connection.connector_type] ?? connection.connector_type})`}
            </option>
          ))}
        </select>
      </label>
      <label className="block text-xs">
        {i18nT("Record type")}
        <select
          aria-label={i18nT("Record type")}
          className="h-8 w-full min-w-0 rounded border border-input bg-background px-2"
          value={typeof config.record_type === "string" ? config.record_type : ""}
          disabled={!spec}
          onChange={(event) => chooseRecordType(event.target.value)}
        >
          <option value="">{i18nT("Choose a record type")}</option>
          {recordTypes.map((item) => (
            <option key={item.name} value={item.name}>
              {item.label}
            </option>
          ))}
        </select>
      </label>
      <label className="block text-xs">
        {i18nT("Operation")}
        <select
          aria-label={i18nT("Operation")}
          className="h-8 w-full min-w-0 rounded border border-input bg-background px-2"
          value={typeof config.operation === "string" ? config.operation : ""}
          disabled={!recordType}
          onChange={(event) => chooseOperation(event.target.value)}
        >
          <option value="">{i18nT("Choose an operation")}</option>
          {(recordType?.operations ?? []).map((operation) => (
            <option key={operation} value={operation}>
              {WRITE_OPERATION_LABELS[operation]
                ? i18nT(WRITE_OPERATION_LABELS[operation])
                : operation}
            </option>
          ))}
        </select>
      </label>
      {inputNames ? (
        <ConnectorWriteFields
          recordType={recordType}
          config={config}
          setConfig={setConfig}
          inputNames={inputNames}
        />
      ) : null}
      {error !== null ? (
        <p role="alert" className="text-xs text-destructive">
          {i18nT("Could not load connections that can write records.")}
        </p>
      ) : null}
      {!loading && !error && connections.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          {i18nT("Connect an app that can write records ({apps}) in this project's connectors first.", {
            apps: types.map((item) => item.display_name).join(", "),
          })}
        </p>
      ) : null}
    </div>
  );
}
