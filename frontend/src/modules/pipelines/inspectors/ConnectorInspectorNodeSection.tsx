import type { AdminConnector } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

import type { ManagedPipelineNodeRead } from "../api";
import { nodeTypeLabel } from "../managedPipelineUi";
import type { ReactNode } from "react";

import { InspectorSection } from "./Inspector";
import { ConnectorBindingEditor } from "./ConnectorBindingEditor";
import type { ConnectorDatatableBindingField } from "../connectorBindingFields";
import { humanConnectorType } from "./connectorInspectorRuntime";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ConnectorInspectorNodeSection({
  connector,
  hasCredentialFields,
  connectionAction,
  stepName,
  onStepNameChange,
  savingAny,
  sortedEligibleUpstreams,
  upstreamDraft,
  onToggleUpstream,
  bindingFields,
  bindingDraft,
  onBindingDraftChange,
  stepDirty,
  onResetStepDraft,
}: {
  connector: AdminConnector;
  hasCredentialFields: boolean;
  connectionAction: ReactNode;
  stepName: string;
  onStepNameChange: (value: string) => void;
  savingAny: boolean;
  sortedEligibleUpstreams: ManagedPipelineNodeRead[];
  upstreamDraft: string[];
  onToggleUpstream: (upstreamNodeKey: string, checked: boolean) => void;
  bindingFields: ConnectorDatatableBindingField[];
  bindingDraft: Record<string, string>;
  onBindingDraftChange: (upstreamNodeKey: string, configField: string) => void;
  stepDirty: boolean;
  onResetStepDraft: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <>
      <InspectorSection label={defineSourceText("Connection")}>
        <div className="flex items-center justify-between gap-3 rounded-md border border-border px-3 py-2.5">
          <div className="min-w-0">
            <div className="truncate font-medium">{connector.display_name}</div>
            <div className="text-label text-muted-foreground">
              {hasCredentialFields
                ? i18nT("{value0} · sign-in saved and hidden", {
                    value0: humanConnectorType(connector.connector_type),
                  })
                : humanConnectorType(connector.connector_type)}
            </div>
          </div>
          {connectionAction}
        </div>
      </InspectorSection>

      <InspectorSection label={defineSourceText("Step")}>
        <div className="space-y-3">
          <label className="block text-meta">
            <span className="mb-1 block text-muted-foreground">
              {i18nT("Name on the canvas")}
            </span>
            <Input
              value={stepName}
              onChange={(event) => onStepNameChange(event.target.value)}
              disabled={savingAny}
              className="h-8 text-meta"
            />
          </label>
          <div className="rounded-md border border-border bg-muted/20 p-3">
            <div className="mb-2 text-label font-medium">
              {i18nT("Wait for earlier steps")}
            </div>
            {sortedEligibleUpstreams.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {i18nT(
                  "No earlier step produces data this connection can use, so it starts the pipeline.",
                )}
              </p>
            ) : (
              <div className="space-y-2">
                {sortedEligibleUpstreams.map((candidate) => (
                  <label
                    key={candidate.node_key}
                    className="flex items-start gap-2 text-meta"
                  >
                    <input
                      type="checkbox"
                      checked={upstreamDraft.includes(candidate.node_key)}
                      onChange={(event) =>
                        onToggleUpstream(
                          candidate.node_key,
                          event.target.checked,
                        )
                      }
                      disabled={savingAny}
                      className="mt-0.5 h-4 w-4 accent-primary"
                    />
                    <span className="min-w-0">
                      <span className="block truncate font-medium">
                        {candidate.display_name || candidate.node_key}
                      </span>
                      <span className="block truncate text-xs text-muted-foreground">
                        {nodeTypeLabel(candidate.node_type)}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            )}
          </div>
          <ConnectorBindingEditor
            upstreams={sortedEligibleUpstreams.filter((candidate) =>
              upstreamDraft.includes(candidate.node_key),
            )}
            fields={bindingFields}
            selections={bindingDraft}
            disabled={savingAny}
            onChange={onBindingDraftChange}
          />
          {stepDirty && (
            <div className="flex justify-end gap-2">
              <Button
                variant="ghost"
                size="sm"
                onClick={onResetStepDraft}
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
      </InspectorSection>
    </>
  );
}
