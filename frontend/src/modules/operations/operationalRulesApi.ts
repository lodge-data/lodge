import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import type { EntityType } from "@/modules/admin/entityTypes/types";
import { humanize } from "./operationsRuntimeFormat";

/** What the project does on its own: a trigger, a condition, one operation. */
export type OperationalRule = {
  id: string;
  name: string;
  description: string | null;
  entity_type: string;
  trigger_kind:
    | "state_entered"
    | "state_dwell"
    | "property_changed"
    | "operation_outcome"
    | "schedule";
  trigger_config: Record<string, unknown>;
  condition: Record<string, unknown>;
  effect_kind: string;
  operation_type_id: string;
  parameter_bindings: Record<string, unknown>;
  enabled: boolean;
  severity?: string;
  timezone_name: string;
  next_fire_at: string | null;
  last_fired_bucket: string | null;
  project_branch_id: string | null;
};

/** One claimed occurrence. `skipped` carries the reason it refused. */
export type OperationalRuleFiring = {
  id: string;
  rule_id: string;
  entity_id: string | null;
  occurrence_key: string;
  status: "succeeded" | "failed" | "skipped";
  operation_run_id: string | null;
  error: string | null;
  retry_count: number;
  created_at: string | null;
};

export async function listOperationalRules(
  projectId: string,
  signal?: AbortSignal,
): Promise<OperationalRule[]> {
  return apiFetch<OperationalRule[]>(
    `/ontology/operational-rules?project_id=${encodeURIComponent(projectId)}`,
    { signal },
  );
}

export async function listRuleFirings(
  ruleId: string,
  limit = 50,
  signal?: AbortSignal,
): Promise<OperationalRuleFiring[]> {
  return apiFetch<OperationalRuleFiring[]>(
    `/ontology/operational-rules/${ruleId}/firings?limit=${limit}`,
    { signal },
  );
}

export async function setRuleEnabled(
  ruleId: string,
  enabled: boolean,
): Promise<OperationalRule> {
  return apiFetch<OperationalRule>(
    `/ontology/operational-rules/${ruleId}/enabled`,
    {
      method: "POST",
      body: JSON.stringify({ enabled }),
    },
  );
}

export type OperationalRuleWrite = Omit<
  OperationalRule,
  | "id"
  | "enabled"
  | "timezone_name"
  | "next_fire_at"
  | "last_fired_bucket"
  | "project_branch_id"
>;

export function saveOperationalRule(
  projectId: string,
  ruleId: string | null,
  draft: OperationalRuleWrite,
): Promise<OperationalRule> {
  return apiFetch<OperationalRule>(
    ruleId ? `/ontology/operational-rules/${ruleId}` : "/ontology/operational-rules",
    {
      method: ruleId ? "PUT" : "POST",
      body: JSON.stringify(ruleId ? draft : { project_id: projectId, ...draft }),
    },
  );
}

/** A trigger's operation-name lookup: id to the action's display name.
 * Built from the project's action list (`workbench.actions` in Ontology
 * Studio); pass an empty object where the caller has no action list. */
export type ActionNameLookup = Record<string, string>;

/** An entity type's display name. Falls back to the humanized raw name
 * (``decision_episode`` -> ``Decision Episode``) only when the type is not in
 * ``entityTypes`` (e.g. it has since been deleted, or the schema is not
 * loaded), matching the operations views' ``humanize`` convention. */
export function entityTypeDisplayName(
  entityTypes: EntityType[],
  name: string,
): string {
  const displayName = entityTypes
    .find((type) => type.name === name)
    ?.display_name?.trim();
  return displayName || humanize(name);
}

/** A property's display name on one entity type. Properties are stored
 * inline in the type's JSONB schema and usually carry no ``display_name``
 * (the backend title-cases the key for the same reason), so the humanized
 * key is the normal label and the declared ``display_name`` wins when set. */
export function propertyDisplayName(
  entityTypes: EntityType[],
  entityTypeName: string,
  propertyName: string,
): string {
  const entityType = entityTypes.find((type) => type.name === entityTypeName);
  const property = (entityType?.properties ?? []).find(
    (candidate) => candidate.name === propertyName,
  );
  const displayName =
    property && typeof property.display_name === "string"
      ? property.display_name.trim()
      : "";
  return displayName || humanize(propertyName);
}

/** Plain-language summary of when a rule wakes. Pass ``entityTypes`` (the
 * project's schema) to show a property's declared display name for a
 * ``property_changed`` trigger; without one the key is humanized. */
export function triggerSummary(
  rule: OperationalRule,
  actionNames: ActionNameLookup = {},
  entityTypes: EntityType[] = [],
): string {
  const config = rule.trigger_config ?? {};
  const state = typeof config.state === "string" ? config.state : null;
  switch (rule.trigger_kind) {
    case "state_entered":
      return state
        ? defineSourceText("When an object enters {value0}", { value0: state })
        : defineSourceText("When an object changes state");
    case "state_dwell": {
      const seconds = Number(config.threshold_seconds ?? 0);
      return state && seconds
        ? defineSourceText("When an object has been in {value0} for {value1}", { value0: state, value1: formatDuration(seconds) })
        : defineSourceText("When an object has waited in a state");
    }
    case "property_changed":
      return config.property
        ? defineSourceText("When {value0} changes", {
            value0: propertyDisplayName(
              entityTypes,
              rule.entity_type,
              String(config.property),
            ),
          })
        : defineSourceText("When a property changes");
    case "operation_outcome": {
      const triggeringOperationId =
        typeof config.operation_type_id === "string" ? config.operation_type_id : null;
      const operationName = triggeringOperationId
        ? (actionNames[triggeringOperationId] ?? null)
        : null;
      if (config.outcome && operationName) {
        return defineSourceText("When {value0} {value1}", {
          value0: operationName,
          value1: String(config.outcome),
        });
      }
      if (operationName) {
        return defineSourceText("When {value0} finishes", { value0: operationName });
      }
      return config.outcome
        ? defineSourceText("When an operation {value0}", { value0: String(config.outcome) })
        : defineSourceText("When an operation finishes");
    }
    case "schedule":
      return config.schedule
        ? defineSourceText("On a schedule ({value0}, {value1})", { value0: String(config.schedule), value1: rule.timezone_name })
        : defineSourceText("On a schedule");
    default:
      return rule.trigger_kind;
  }
}

/** A dwell threshold as a pluralized day/hour/minute count. */
export function formatDuration(seconds: number): string {
  if (seconds % 86400 === 0) {
    const days = seconds / 86400;
    return defineSourceText("{count, plural, one {# day} other {# days}}", {
      count: days,
    });
  }
  if (seconds % 3600 === 0) {
    const hours = seconds / 3600;
    return defineSourceText("{count, plural, one {# hour} other {# hours}}", {
      count: hours,
    });
  }
  const minutes = Math.max(1, Math.round(seconds / 60));
  return defineSourceText("{count, plural, one {# minute} other {# minutes}}", {
    count: minutes,
  });
}
