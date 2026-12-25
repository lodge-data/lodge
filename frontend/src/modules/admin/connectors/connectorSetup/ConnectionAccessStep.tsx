import { useState } from "react";
import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import { AudiencePicker } from "@/modules/connections/directory/AudiencePicker";
import { CapabilityPanel } from "@/modules/connections/directory/CapabilityPanel";
import {
  changeCapabilities,
  connectorProfile,
} from "@/modules/connections/directory/connectorCapabilities";
import { defaultAccessSummary } from "./defaultAccess";
import { OPEN_POLICY, type ConnectionAccess, type ConnectionPolicy } from "./types";

/** Who can use a new connection and what it may do: the same sharing control
 *  and capability list the Connections pages use. When `collapsible` is true,
 *  shows one plain summary of the active defaults with a Change toggle instead
 *  of checkboxes up front. */
export function ConnectionAccessStep({
  value,
  onChange,
  projects,
  projectId,
  canShareTenant,
  spec,
  policy = OPEN_POLICY,
  supportedActions,
  collapsible = false,
}: {
  value: ConnectionAccess;
  onChange: (value: ConnectionAccess) => void;
  projects: { id: string; name: string }[];
  projectId: string;
  canShareTenant: boolean;
  spec: ConnectorTypeSpec;
  policy?: ConnectionPolicy;
  supportedActions: string[];
  collapsible?: boolean;
}) {
  const [expanded, setExpanded] = useState(false);
  const projectName =
    projects.find((item) => item.id === projectId)?.name ??
    defineSourceText("this project");
  const summary = defaultAccessSummary({
    spec,
    access: value,
    projectName,
    supportedActions,
  });

  if (collapsible && !expanded) {
    return (
      <div className="space-y-1.5 rounded-lg border bg-surface-raised px-3.5 py-3 text-body">
        <p className="text-muted-foreground">
          {summary.sentence}{" "}
          <button
            type="button"
            className="font-medium text-foreground underline underline-offset-2 hover:text-primary"
            onClick={() => setExpanded(true)}
          >
            {defineSourceText("Change")}
          </button>
        </p>
        {summary.adminNote && (
          <p className="text-xs text-amber-700 dark:text-amber-400">
            {summary.adminNote}
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {collapsible && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-surface-raised px-3.5 py-2 text-label text-muted-foreground">
          <span className="min-w-0 flex-1">{summary.sentence}</span>
          <button
            type="button"
            className="shrink-0 font-medium text-foreground underline underline-offset-2 hover:text-primary"
            onClick={() => setExpanded(false)}
          >
            {defineSourceText("Hide options")}
          </button>
        </div>
      )}
      <AudiencePicker
        value={value}
        onChange={onChange}
        projects={projects}
        projectId={projectId}
        canShareTenant={canShareTenant}
        policy={policy}
      />
      <CapabilityPanel
        provider={spec.display_name}
        reads={connectorProfile(spec).reads}
        changes={changeCapabilities(spec, supportedActions)}
        value={value}
        onChange={onChange}
        policy={policy}
      />
    </div>
  );
}
