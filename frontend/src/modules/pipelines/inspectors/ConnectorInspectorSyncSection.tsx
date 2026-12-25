import { IconTrash } from "@tabler/icons-react";

import type { AdminConnector } from "@/api/types";
import { Button } from "@/components/ui/button";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunNodeRead,
} from "../api";
import {
  InspectorFact,
  InspectorRelativeTime,
  InspectorSection,
} from "./Inspector";
import { PipelineRunSection } from "./ConnectorInspectorRunSection";
import { SyncWarnings } from "@/modules/connections/SyncWarnings";
import { AISettingsAction } from "@/components/AISettingsAction";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function ConnectorInspectorSyncSection({
  connector,
  runNode,
  definition,
  savingAny,
  purgingData,
  onPurgeConnectorData,
}: {
  connector: AdminConnector;
  runNode?: ManagedPipelineRunNodeRead | null;
  definition: ManagedPipelineDefinition;
  savingAny: boolean;
  purgingData: boolean;
  onPurgeConnectorData: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      {connector.last_error_message && (
        <InspectorSection label={defineSourceText("Last error")}>
          <div className="rounded border border-red-300 bg-red-50 px-3 py-2 text-label text-red-800 dark:bg-red-950/40 dark:text-red-200">
            <div className="font-semibold">
              {connector.last_error_kind ?? i18nT("unknown")}
              {connector.last_error_at && (
                <span className="ml-2 font-normal text-red-700/80 dark:text-red-300/80">
                  ·{" "}
                  {new Date(connector.last_error_at).toLocaleString(
                    getActiveLocale(),
                  )}
                </span>
              )}
            </div>
            <div className="mt-1 break-words font-mono">
              {connector.last_error_message}
            </div>
            <AISettingsAction
              errorCode={connector.last_error_code}
              className="mt-2"
            />
          </div>
        </InspectorSection>
      )}

      <InspectorSection label={defineSourceText("Recent activity")}>
        <InspectorFact
          label={defineSourceText("Last sync")}
          value={<InspectorRelativeTime iso={connector.last_sync_at} />}
        />
        <SyncWarnings summary={connector.last_sync_summary} />
        <InspectorFact
          label={defineSourceText("Failed syncs in a row")}
          value={
            connector.consecutive_failures > 0 ? (
              <span className="text-red-700 dark:text-red-300">
                {connector.consecutive_failures}
              </span>
            ) : (
              <span className="text-muted-foreground">0</span>
            )
          }
        />
        <p className="text-xs text-muted-foreground">
          {i18nT(
            "Scheduling belongs to the pipeline. This node runs when the canvas reaches it during a manual or scheduled pipeline run.",
          )}
        </p>
        <div className="pt-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={onPurgeConnectorData}
            disabled={savingAny}
            className="border-destructive/40 text-destructive hover:bg-destructive/10"
          >
            <IconTrash className="mr-1 h-3.5 w-3.5" />
            {purgingData ? i18nT("Deleting...") : i18nT("Delete synced data")}
          </Button>
        </div>
      </InspectorSection>

      {runNode && (
        <PipelineRunSection
          runNode={runNode}
          projectId={definition.project_id}
        />
      )}
    </>
  );
}
