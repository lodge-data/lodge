import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/api/client";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { defineSourceText } from "@/lib/i18n";
import { SourceSelectionStep } from "@/modules/admin/connectors/connectorSetup/SourceSelectionStep";
import { toSchemaDataTableOption } from "@/modules/admin/connectors/connectorSetup/helpers";
import {
  RESOURCE_PICKERS,
  hasScope,
} from "@/modules/admin/connectors/connectorSetup/resourcePickers";
import type { ConnectedAccount } from "@/modules/admin/connectors/connectorSetup/types";
import type { SchemaFormDataTableOption } from "@/modules/admin/connectors/SchemaForm";
import { validateSchema } from "@/modules/admin/connectors/schemaValidation";
import { stripDisplayName } from "@/modules/admin/connectors/schemaUtils";
import { fetchProjectDataTables } from "@/modules/transforms/api";
import type { ProjectConnection } from "../useProjectConnections";
import { editableConfig, usesDataTables } from "./changeSource";

/** Change anything a saved connection reads, with the same choices as when it was set up. */
export function ChangeSourceDialog({
  source,
  account,
  spec,
  projectId,
  onClose,
  onSaved,
}: {
  source: ProjectConnection;
  /** The login it uses. Unset for a key saved in the project, or public data. */
  account: ConnectedAccount | undefined;
  spec: ConnectorTypeSpec;
  projectId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [config, setConfig] = useState<SchemaFormValue>(() =>
    editableConfig(spec, source.config_json ?? {}, Boolean(account)),
  );
  const picks = Boolean(account && RESOURCE_PICKERS[spec.connector_type]);
  const [everything, setEverything] = useState(
    () => picks && !hasScope(spec.connector_type, config),
  );
  const [showErrors, setShowErrors] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tables, setTables] = useState<SchemaFormDataTableOption[]>([]);
  const readsTables = usesDataTables(spec);
  const [tablesLoading, setTablesLoading] = useState(readsTables);

  useEffect(() => {
    if (!readsTables) return;
    const controller = new AbortController();
    fetchProjectDataTables(projectId, controller.signal)
      .then((rows) => setTables(rows.map(toSchemaDataTableOption)))
      .catch(() => undefined)
      .finally(() => {
        if (!controller.signal.aborted) setTablesLoading(false);
      });
    return () => controller.abort();
  }, [projectId, readsTables]);

  const errors = useMemo(
    () => validateSchema(stripDisplayName(spec.config_schema), config),
    [spec, config],
  );
  // Clearing every tick is not a way to choose everything.
  const nothingPicked = picks && !everything && !hasScope(spec.connector_type, config);

  const save = async () => {
    setShowErrors(true);
    if (Object.keys(errors).length > 0) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/connectors/${source.id}`, {
        method: "PATCH",
        body: JSON.stringify({ config_json: config }),
      });
      onSaved();
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : defineSourceText("Could not save."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="max-h-[90vh] max-w-4xl overflow-y-auto"
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogTitle>
          {defineSourceText("What {value0} syncs", { value0: source.display_name })}
        </DialogTitle>
        <SourceSelectionStep
          spec={spec}
          accountId={account?.id}
          projectId={projectId}
          canBrowse
          reach={account?.resource_config}
          value={config}
          onChange={setConfig}
          everything={everything}
          onEverythingChange={setEverything}
          errors={showErrors ? errors : {}}
          datatableOptions={tables}
          datatablesLoading={tablesLoading}
          fixed={spec.fixed_settings}
        />
        <p className="text-xs text-muted-foreground">
          {defineSourceText(
            "The next sync uses these settings. Data already brought in stays.",
          )}
        </p>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            {defineSourceText("Cancel")}
          </Button>
          <Button disabled={busy || nothingPicked} onClick={() => void save()}>
            {defineSourceText("Save")}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
