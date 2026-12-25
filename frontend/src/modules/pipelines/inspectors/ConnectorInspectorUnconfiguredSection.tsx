import type { ReactNode } from "react";
import type { AdminConnector } from "@/api/types";
import { Button } from "@/components/ui/button";

import { InspectorSection } from "./Inspector";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function ConnectorInspectorUnconfiguredSection({
  shellLabel,
  compatibleExistingConnectors,
  existingConnectorId,
  onExistingConnectorIdChange,
  savingExistingConnector,
  onUseExistingConnector,
  onCreateConnector,
  connectAccountButton,
  shellConnectorType,
}: {
  shellLabel: string;
  compatibleExistingConnectors: AdminConnector[];
  existingConnectorId: string;
  onExistingConnectorIdChange: (id: string) => void;
  savingExistingConnector: boolean;
  onUseExistingConnector: () => void;
  onCreateConnector?: (connectorType?: string | null) => void;
  /** The step's sign-in flow. When present it is the one way to add a new account. */
  connectAccountButton?: ReactNode;
  shellConnectorType: string | null;
}) {
  const hasExisting = compatibleExistingConnectors.length > 0;
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <InspectorSection label={defineSourceText("Configure {value0}", { value0: shellLabel })}>
      <div className="grid gap-3">
        {hasExisting && (
          <div className="rounded-md border border-border bg-muted/20 p-3">
            <div className="text-sm font-medium">
              {i18nT("Use existing connection")}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {i18nT(
                "Attach an already authorized {value0} connection from this project to the pipeline step.",
                { value0: shellLabel },
              )}
            </p>
            <div className="mt-3 flex gap-2">
              <select
                value={existingConnectorId}
                onChange={(event) =>
                  onExistingConnectorIdChange(event.target.value)
                }
                disabled={savingExistingConnector}
                className="h-9 min-w-0 flex-1 rounded-md border border-input bg-background px-3 text-sm"
              >
                {compatibleExistingConnectors.map((candidate) => (
                  <option key={candidate.id} value={candidate.id}>
                    {candidate.display_name}
                  </option>
                ))}
              </select>
              <Button
                type="button"
                size="sm"
                onClick={onUseExistingConnector}
                disabled={!existingConnectorId || savingExistingConnector}
              >
                {savingExistingConnector
                  ? i18nT("Attaching...")
                  : i18nT("Use connection")}
              </Button>
            </div>
          </div>
        )}
        <div
          className={
            hasExisting
              ? "rounded-md border border-dashed border-border p-3"
              : "rounded-md border border-border bg-muted/20 p-3"
          }
        >
          <div className="text-sm font-medium">
            {i18nT("Create new connection")}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {i18nT(
              "Enter settings and credentials for a new {value0} connection. Lodge stores the encrypted connection record behind the node and attaches it here automatically.",
              { value0: shellLabel },
            )}
          </p>
          {connectAccountButton ? (
            <div className="mt-3">{connectAccountButton}</div>
          ) : onCreateConnector && shellConnectorType ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => onCreateConnector(shellConnectorType)}
              className="mt-3"
            >
              {i18nRich("Configure new {value0} connection", {
                value0: shellLabel,
              })}
            </Button>
          ) : null}
        </div>
      </div>
    </InspectorSection>
  );
}
