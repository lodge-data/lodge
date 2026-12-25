import { apiFetch, ApiRequestError } from "@/api/client";
import type {
  AdminConnector,
  ConnectorTypeSpec,
  SchemaFormValue,
} from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { stripDisplayName } from "../schemaUtils";
import { validateSchema } from "../schemaValidation";
import type { SchemaFormDataTableOption } from "../SchemaForm";
import { validateConnectorConfigForUi } from "./helpers";
import {
  runsScheduledPipelines,
  type AddConnectorCreatePayload,
  type ConnectedAccount,
  type ConnectionAccess,
} from "./types";

export interface SubmitConnectorSetupParams {
  selectedSpec: ConnectorTypeSpec;
  projectId: string;
  displayName: string;
  effectiveConfig: SchemaFormValue;
  effectiveCredentials: SchemaFormValue;
  accountId: string;
  accountOptions: ConnectedAccount[];
  reuseId: string | null;
  reusedAccount: ConnectedAccount | null | undefined;
  newKeyAccess: ConnectionAccess;
  requiredActions: string[];
  requireBackground: boolean;
  datatableOptions: SchemaFormDataTableOption[];
  createConnector?: (
    payload: AddConnectorCreatePayload,
  ) => Promise<AdminConnector>;
}

export type SubmitConnectorSetupResult =
  | { ok: true; created: AdminConnector }
  | { ok: false; error: string };

/** Validate and save a new connector binding from the guided setup wizard. */
export async function submitConnectorSetup({
  selectedSpec,
  projectId,
  displayName,
  effectiveConfig,
  effectiveCredentials,
  accountId,
  accountOptions,
  reuseId,
  reusedAccount,
  newKeyAccess,
  requiredActions,
  requireBackground,
  datatableOptions,
  createConnector,
}: SubmitConnectorSetupParams): Promise<SubmitConnectorSetupResult> {
  if (!projectId) {
    return { ok: false, error: defineSourceText("Pick a project") };
  }
  if (!displayName.trim()) {
    return { ok: false, error: defineSourceText("Display name is required") };
  }

  const cfgErrs = validateSchema(
    stripDisplayName(selectedSpec.config_schema),
    effectiveConfig,
  );
  const credErrs =
    selectedSpec.supports_oauth || accountId || reuseId
      ? {}
      : validateSchema(selectedSpec.credentials_schema, effectiveCredentials);
  if (Object.keys(cfgErrs).length > 0 || Object.keys(credErrs).length > 0) {
    return {
      ok: false,
      error: defineSourceText("Fix the highlighted fields and try again"),
    };
  }
  const semanticError = validateConnectorConfigForUi(
    selectedSpec,
    effectiveConfig,
    datatableOptions,
  );
  if (semanticError) {
    return { ok: false, error: semanticError };
  }

  const selectedAccess =
    accountOptions.find((item) => item.id === accountId) ??
    reusedAccount ??
    newKeyAccess;
  if (
    !requiredActions.every((action) =>
      selectedAccess.allowed_actions.includes(action),
    ) ||
    (requireBackground && !runsScheduledPipelines(selectedAccess))
  ) {
    return {
      ok: false,
      error: defineSourceText(
        "Allow the access required by this step before continuing.",
      ),
    };
  }

  if (selectedSpec.supports_oauth && !accountId) {
    return {
      ok: false,
      error: defineSourceText("Sign in to your account first."),
    };
  }

  const payload: AddConnectorCreatePayload = {
    project_id: projectId,
    connector_type: selectedSpec.connector_type,
    display_name: displayName.trim(),
    config: effectiveConfig,
    // A reused key is copied on the server. No key travels from here.
    credentials: reuseId ? {} : effectiveCredentials,
    reuse_credentials_from_connector_id: reuseId || undefined,
    account_id: accountId || undefined,
    access: selectedSpec.supports_oauth ? undefined : newKeyAccess,
  };

  try {
    const created = createConnector
      ? await createConnector(payload)
      : await apiFetch<AdminConnector>("/connectors", {
          method: "POST",
          body: JSON.stringify(payload),
        });
    return { ok: true, created };
  } catch (err) {
    if (err instanceof ApiRequestError) {
      return { ok: false, error: err.detail ?? err.message };
    }
    if (err instanceof Error) {
      return { ok: false, error: err.message };
    }
    return {
      ok: false,
      error: defineSourceText("Failed to create connector"),
    };
  }
}
