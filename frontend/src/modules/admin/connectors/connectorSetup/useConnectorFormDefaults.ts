import { useMemo } from "react";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { stripDisplayName } from "../schemaUtils";
import { materializeSchemaDefaults } from "../schemaValidation";

export function useConnectorFormDefaults(
  spec: ConnectorTypeSpec | null,
  config: SchemaFormValue,
  credentials: SchemaFormValue,
) {
  const effectiveConfig = useMemo(
    () =>
      spec
        ? materializeSchemaDefaults(
            stripDisplayName(spec.config_schema),
            config,
          )
        : config,
    [config, spec],
  );
  const effectiveCredentials = useMemo(
    () =>
      spec
        ? materializeSchemaDefaults(spec.credentials_schema, credentials)
        : credentials,
    [credentials, spec],
  );
  return { effectiveConfig, effectiveCredentials };
}
