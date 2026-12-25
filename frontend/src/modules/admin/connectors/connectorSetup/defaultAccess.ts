import type { ConnectorTypeSpec } from "@/api/types";
import { defineSourceText } from "@/lib/i18n";
import {
  OPEN_POLICY,
  type ConnectionAccess,
  type ConnectionPolicy,
} from "./types";

/** Providers whose write permissions require an organization administrator. */
const ORG_ADMIN_WRITE_CONNECTORS = new Set(["google_directory"]);

/**
 * Sensible defaults for a new connection, driven from the connector definition
 * and tenant policy: reads on, all supported write-back permissions on when
 * allowed, unattended scheduled syncs on when allowed, scoped to this project.
 */
export function defaultConnectionAccess({
  projectId,
  supportedActions,
  policy = OPEN_POLICY,
  requiredActions = [],
}: {
  projectId: string;
  supportedActions: string[];
  policy?: ConnectionPolicy;
  requiredActions?: string[];
}): ConnectionAccess {
  const shareInProject = Boolean(projectId) && policy.allow_sharing;
  const writes = policy.allow_writes
    ? supportedActions.filter((action) => action !== "read")
    : [];
  const allowedActions = [
    ...new Set(["read", ...writes, ...requiredActions]),
  ];
  return {
    audience: shareInProject ? "projects" : "personal",
    project_ids: shareInProject ? [projectId] : [],
    allowed_actions: allowedActions,
    background_enabled: shareInProject && policy.allow_background,
  };
}

/**
 * One plain, scannable sentence describing what Lodge will do with the chosen
 * connection access, plus an org-admin note when applicable.
 */
export function defaultAccessSummary({
  spec,
  access,
  projectName,
  supportedActions,
}: {
  spec: Pick<ConnectorTypeSpec, "connector_type" | "display_name">;
  access: ConnectionAccess;
  projectName: string;
  supportedActions: string[];
}): { sentence: string; adminNote: string | null } {
  const provider = spec.display_name;
  const hasSupportedWrites = supportedActions.some((a) => a !== "read");
  const writesEnabled = access.allowed_actions.some((a) => a !== "read");
  const scheduled = access.background_enabled || access.audience === "personal";

  let capability: string;
  if (writesEnabled && scheduled) {
    capability = defineSourceText(
      "Lodge reads what you pick, keeps {value0} updated when you edit in Lodge, and syncs on schedule.",
      { value0: provider },
    );
  } else if (writesEnabled) {
    capability = defineSourceText(
      "Lodge reads what you pick and keeps {value0} updated when you edit in Lodge.",
      { value0: provider },
    );
  } else if (scheduled) {
    capability = hasSupportedWrites
      ? defineSourceText(
          "Lodge reads what you pick from {value0} and syncs on schedule. Write-back is off.",
          { value0: provider },
        )
      : defineSourceText(
          "Lodge reads what you pick from {value0} and syncs on schedule.",
          { value0: provider },
        );
  } else {
    capability = defineSourceText(
      "Lodge reads what you pick from {value0} when you run a sync.",
      { value0: provider },
    );
  }

  let audience: string;
  if (access.audience === "personal") {
    audience = defineSourceText("Only you can use this login.");
  } else if (access.audience === "tenant") {
    audience = defineSourceText(
      "Everyone in your organization can use it. Your sign-in stays private to you.",
    );
  } else if (access.project_ids.length <= 1) {
    audience = defineSourceText(
      "Only {value0} can use it. Your sign-in stays private to you.",
      { value0: projectName },
    );
  } else {
    audience = defineSourceText(
      "{value0} projects can use it. Your sign-in stays private to you.",
      { value0: String(access.project_ids.length) },
    );
  }

  const adminNote =
    writesEnabled && ORG_ADMIN_WRITE_CONNECTORS.has(spec.connector_type)
      ? defineSourceText(
          "Editing {value0} requires an organization admin account.",
          { value0: provider },
        )
      : null;

  return { sentence: `${capability} ${audience}`, adminNote };
}
