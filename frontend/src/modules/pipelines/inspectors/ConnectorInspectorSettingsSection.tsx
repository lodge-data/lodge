import type {
  AdminConnector,
  ConnectorTypeSpec,
  SchemaFormValue,
} from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  SchemaForm,
  type SchemaFormDataTableOption,
} from "@/modules/admin/connectors/SchemaForm";

import {
  InspectorDisclosure,
  InspectorJsonBlock,
  InspectorSection,
} from "./Inspector";
import { hasConfigValue } from "./nodeContractModel";
import { RuntimeInputSummary } from "./RuntimeInputSummary";
import type { ConnectorRuntimeInputDetail } from "./connectorInspectorRuntime";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ConnectorInspectorSettingsSection({
  connector,
  spec,
  specError,
  nodeKey,
  hasCredentialFields,
  credentials,
  onCredentialsChange,
  credentialErrors,
  credentialError,
  credentialsDirty,
  savingCredentials,
  onSaveCredentials,
  editableSchema,
  runtimeInputDetails,
  schemaFormProviderConfig,
  onProviderConfigChange,
  providerErrors,
  schemaDatatableOptions,
  datatablesLoading,
  runtimeBoundFields,
  providerConfigDirty,
  onResetProviderConfig,
  savingAny,
  providerConfig,
  savedProviderConfig,
}: {
  connector: AdminConnector;
  spec: ConnectorTypeSpec | null;
  specError: string | null;
  nodeKey: string;
  hasCredentialFields: boolean;
  credentials: SchemaFormValue;
  onCredentialsChange: (value: SchemaFormValue) => void;
  credentialErrors: Record<string, string>;
  credentialError: string | null;
  credentialsDirty: boolean;
  savingCredentials: boolean;
  onSaveCredentials: () => void;
  editableSchema: ConnectorTypeSpec["config_schema"] | null;
  runtimeInputDetails: ConnectorRuntimeInputDetail[];
  schemaFormProviderConfig: SchemaFormValue;
  onProviderConfigChange: (value: SchemaFormValue) => void;
  providerErrors: Record<string, string>;
  schemaDatatableOptions: SchemaFormDataTableOption[];
  datatablesLoading: boolean;
  runtimeBoundFields: Set<string>;
  providerConfigDirty: boolean;
  onResetProviderConfig: () => void;
  savingAny: boolean;
  providerConfig: SchemaFormValue;
  savedProviderConfig: SchemaFormValue;
}) {
  const { t: i18nT } = useI18n();
  // Split by the saved settings, not the draft, so a field does not jump
  // between sections while someone is typing into it.
  const moreFields = optionalUnsetFields(editableSchema, savedProviderConfig);
  const mainHidden = new Set([...runtimeBoundFields, ...moreFields]);
  const moreHidden = new Set([
    ...runtimeBoundFields,
    ...Object.keys(editableSchema?.properties ?? {}).filter(
      (key) => !moreFields.includes(key),
    ),
  ]);
  const renderForm = (hiddenFields: Set<string>, idPrefix: string) =>
    spec && editableSchema ? (
      <SchemaForm
        schema={editableSchema}
        value={schemaFormProviderConfig}
        onChange={onProviderConfigChange}
        errors={providerErrors}
        features={spec.features}
        datatableOptions={schemaDatatableOptions}
        datatablesLoading={datatablesLoading}
        hiddenFields={hiddenFields}
        idPrefix={idPrefix}
      />
    ) : null;
  return (
    <>
      {spec && hasCredentialFields && (
        <InspectorSection label={defineSourceText("Sign-in")}>
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "Saved sign-in details are encrypted and never shown again. Enter new values to replace them.",
              )}
            </p>
            <SchemaForm
              schema={spec.credentials_schema}
              value={credentials}
              onChange={onCredentialsChange}
              errors={credentialErrors}
              idPrefix={`pipeline-connector-credentials-${nodeKey}`}
            />
            {credentialError && (
              <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
                {credentialError}
              </div>
            )}
            <div className="flex justify-end">
              <Button
                size="sm"
                onClick={onSaveCredentials}
                disabled={!credentialsDirty || savingCredentials}
              >
                {savingCredentials
                  ? i18nT("Saving...")
                  : i18nT("Save sign-in")}
              </Button>
            </div>
          </div>
        </InspectorSection>
      )}

      <InspectorSection label={defineSourceText("Settings")}>
        {specError && (
          <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-800 dark:text-amber-100">
            {specError}
          </div>
        )}
        {!spec && !specError && (
          <div className="text-xs text-muted-foreground">
            {i18nT("Loading settings…")}
          </div>
        )}
        {spec &&
          editableSchema &&
          Object.keys(editableSchema.properties ?? {}).length === 0 && (
            <div className="rounded border border-dashed border-border p-3 text-xs text-muted-foreground">
              {i18nT("This connection has no settings to change.")}
            </div>
          )}
        {spec &&
          editableSchema &&
          Object.keys(editableSchema.properties ?? {}).length > 0 && (
            <div className="space-y-3">
              <RuntimeInputSummary details={runtimeInputDetails} />
              {renderForm(mainHidden, `pipeline-connector-${nodeKey}`)}
              {moreFields.length > 0 ? (
                <details
                  className="rounded-md border border-border"
                  open={moreFields.some((field) => field in providerErrors)}
                >
                  <summary className="cursor-pointer select-none px-3 py-2 text-label font-medium">
                    {i18nT("More settings ({count})", {
                      count: moreFields.length,
                    })}
                  </summary>
                  <div className="border-t border-border px-3 py-3">
                    {renderForm(
                      moreHidden,
                      `pipeline-connector-${nodeKey}-more`,
                    )}
                  </div>
                </details>
              ) : null}
              {providerConfigDirty && (
                <div className="flex justify-end gap-2">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={onResetProviderConfig}
                    disabled={savingAny}
                  >
                    {i18nT("Undo changes")}
                  </Button>
                  <span className="self-center text-xs text-muted-foreground">
                    {i18nT("Unsaved changes")}
                  </span>
                </div>
              )}
            </div>
          )}
      </InspectorSection>

      <InspectorDisclosure summary={defineSourceText("Technical details")}>
        <InspectorJsonBlock
          value={{
            connector_id: connector.id,
            connector_type: connector.connector_type,
            node_connector_config: providerConfig,
          }}
        />
      </InspectorDisclosure>
    </>
  );
}

/** Optional fields with no saved value; they go behind "More settings". */
function optionalUnsetFields(
  schema: ConnectorTypeSpec["config_schema"] | null,
  saved: SchemaFormValue,
): string[] {
  const required = new Set(schema?.required ?? []);
  return Object.keys(schema?.properties ?? {}).filter(
    (key) =>
      !required.has(key) &&
      !hasConfigValue((saved as Record<string, unknown>)[key]),
  );
}
