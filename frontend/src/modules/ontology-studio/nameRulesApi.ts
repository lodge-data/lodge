import { apiFetch } from "@/api/client";

const BASE = "/admin/entity-resolution-name-rules";

export type NameRuleDecision = "same_entity" | "adjudicate";

export interface NameGroup {
  normalized_name: string;
  display_name: string;
  record_count: number;
  /** Comparisons the adjudicator makes for this group today. */
  pairwise: number;
  /** Links a `same_entity` rule needs instead: merging is transitive. */
  spanning: number;
  share_of_total: number;
  cumulative_share: number;
  sample_contexts: string[];
  rule_decision: NameRuleDecision | null;
}

export interface NameGroupReport {
  entity_type_name: string;
  duplicate_groups: number;
  total_pairwise: number;
  listed_groups: number;
  offset: number;
  groups: NameGroup[];
  contract_version: number | null;
}

export interface NameRuleChange {
  name: string;
  /** null removes the rule for that name. */
  decision: NameRuleDecision | null;
  note?: string;
}

export function fetchNameGroupReport(
  projectId: string,
  entityTypeName: string,
  limit: number,
  offset: number,
  signal?: AbortSignal,
): Promise<NameGroupReport> {
  const params = new URLSearchParams({
    project_id: projectId,
    entity_type_name: entityTypeName,
    limit: String(limit),
    offset: String(offset),
  });
  return apiFetch<NameGroupReport>(`${BASE}/report?${params}`, { signal });
}

export function appendNameGroupReport(
  current: NameGroupReport | null,
  page: NameGroupReport,
): NameGroupReport {
  if (!current || page.offset === 0) return page;
  const groups = new Map(
    current.groups.map((group) => [group.normalized_name, group]),
  );
  for (const group of page.groups) groups.set(group.normalized_name, group);
  return {
    ...page,
    offset: 0,
    listed_groups: groups.size,
    groups: [...groups.values()],
  };
}

/**
 * Apply a batch of decisions.
 *
 * Rules are contract policy, so every save mints a new contract version. The
 * UI therefore stages edits and submits them together: settling twelve names
 * should produce one version, not twelve.
 */
export function saveNameRules(input: {
  projectId: string;
  entityTypeName: string;
  changes: NameRuleChange[];
}): Promise<{ contract_version: number; rules: unknown[] }> {
  return apiFetch(BASE, {
    method: "PUT",
    body: JSON.stringify({
      project_id: input.projectId,
      entity_type_name: input.entityTypeName,
      changes: input.changes,
      approved_via: "human",
    }),
  });
}

/**
 * Comparisons removed by the rules currently approved, and what remains.
 *
 * Reported against the report's own total rather than the listed rows: the
 * listing is capped, and measuring the saving against a truncated denominator
 * would overstate it.
 */
export function ruleSavings(
  report: NameGroupReport | null,
  staged: Map<string, NameRuleDecision | null>,
): { avoided: number; share: number } {
  if (!report) return { avoided: 0, share: 0 };
  const avoided = report.groups
    .filter((group) => {
      const pending = staged.get(group.normalized_name);
      const decision = pending === undefined ? group.rule_decision : pending;
      return decision === "same_entity";
    })
    .reduce((total, group) => total + group.pairwise, 0);
  return {
    avoided,
    share: report.total_pairwise ? avoided / report.total_pairwise : 0,
  };
}
