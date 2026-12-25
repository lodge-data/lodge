import { defineSourceText as i18nT } from "@/lib/i18n";
import { apiFetch } from "@/api/client";
import { accessControlRequest } from "../accessControlApi";
import type { Dimension } from "./api";

/** One project that uses a tenant dimension, with the name that project gives it. */
export interface DimensionProject {
  project_id: string;
  project_name: string;
  key: string;
}
/** A dimension of the organization as the combine walkthrough lists it. */
export interface TenantDimension {
  id: string;
  kind: "scope" | "marking";
  name: string;
  key: string;
  tenant_wide: boolean;
  case_sensitive: boolean;
  administering_project_id: string;
  key_count: number;
  sealed_key_count: number;
  projects: DimensionProject[];
}
export interface UnifyCounts {
  keys_moved: number;
  keys_merged: number;
  tuples_rewritten: number;
  grants_collapsed: number;
  grants_rewritten: number;
  rules_rewritten: number;
  visibility_rows: number;
}
export interface UnifyResult {
  id: string;
  dimension_id: string;
  key: string;
  project_ids: string[];
  counts: UnifyCounts;
}
export interface UnifyRequest {
  survivor_id: string;
  merged_ids: string[];
  key: string;
  name: string;
}

export const MAX_MERGED = 50;
export const MAX_KEY = 64;
export const MAX_NAME = 200;

export function listTenantDimensions(
  tenantId: string | null,
): Promise<{ dimensions: TenantDimension[] }> {
  return apiFetch(
    "/admin/access/vocabulary/dimensions",
    accessControlRequest(tenantId),
  );
}

export function unifyDimensions(
  tenantId: string | null,
  body: UnifyRequest,
): Promise<UnifyResult> {
  return apiFetch(
    "/admin/access/vocabulary/unify",
    accessControlRequest(tenantId, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  );
}

/** Whether a dimension is shared by several projects or the whole organization. */
export const isShared = (
  dimension: Pick<Dimension, "tenant_wide" | "project_count">,
) => Boolean(dimension.tenant_wide) || (dimension.project_count ?? 0) > 1;

/** Short badge text for a dimension in a list, or null when it is private to one project. */
export function sharedBadge(
  dimension: Pick<Dimension, "tenant_wide" | "project_count">,
): string | null {
  const count = dimension.project_count ?? 0;
  if (count > 1)
    return i18nT("{count, plural, one {# project} other {# projects}}", {
      count,
    });
  return dimension.tenant_wide ? i18nT("Whole organization") : null;
}

/** Dimensions that may be merged into `survivor`: the same kind and case rule. */
export function mergeCandidates(
  all: TenantDimension[],
  survivor: TenantDimension | undefined,
): TenantDimension[] {
  if (!survivor) return [];
  return all.filter(
    (item) =>
      item.id !== survivor.id &&
      item.kind === survivor.kind &&
      item.case_sensitive === survivor.case_sensitive,
  );
}

export const projectNames = (dimensions: TenantDimension[]): string[] =>
  [
    ...new Set(
      dimensions.flatMap((item) => item.projects.map((p) => p.project_name)),
    ),
  ].sort((a, b) => a.localeCompare(b));

/** The reason the first step cannot continue, or null when it can. */
export function chooseProblem(
  survivor: TenantDimension | undefined,
  merged: TenantDimension[],
): string | null {
  if (!survivor) return i18nT("Choose the dimension to keep.");
  if (merged.length === 0)
    return i18nT("Choose at least one dimension to combine into it.");
  if (merged.length > MAX_MERGED)
    return i18nT("Combine at most {count} dimensions at a time.", {
      count: MAX_MERGED,
    });
  return null;
}

/** The reason the naming step cannot continue, or null when it can. */
export function nameProblem(name: string, key: string): string | null {
  if (!name.trim()) return i18nT("Enter a name for the combined dimension.");
  if (name.trim().length > MAX_NAME)
    return i18nT("The name can be at most {count} characters.", {
      count: MAX_NAME,
    });
  if (!key.trim()) return i18nT("Enter a key for the combined dimension.");
  if (key.trim().length > MAX_KEY)
    return i18nT("The key can be at most {count} characters.", {
      count: MAX_KEY,
    });
  return null;
}

/** The reason the naming step cannot continue, or null when it can. */
export function createNameProblem(name: string, key: string): string | null {
  if (!name.trim() || !key.trim()) return i18nT("Enter a name and a key.");
  if (name.trim().length > MAX_NAME || key.trim().length > MAX_KEY)
    return i18nT(
      "The name can be at most {name} characters and the key {key}.",
      {
        name: MAX_NAME,
        key: MAX_KEY,
      },
    );
  return null;
}

/** The plain-language statements the review step shows before anything changes. */
export function reviewLines(
  survivor: TenantDimension,
  merged: TenantDimension[],
  name: string,
  key: string,
): string[] {
  const all = [survivor, ...merged];
  const projects = projectNames(all);
  const kept = i18nT("{name} in {projects}", {
    name: survivor.name,
    projects: projectNames([survivor]).join(", "),
  });
  const removed = merged.map((item) =>
    i18nT("{name} in {projects}", {
      name: item.name,
      projects: projectNames([item]).join(", "),
    }),
  );
  const renamed = name.trim() !== survivor.name;
  const lines = [
    renamed
      ? i18nT(
          "{kept} is kept and renamed {name}, with the organization-wide key {key}.",
          { kept, name: name.trim(), key: key.trim() },
        )
      : i18nT("{kept} is kept, with the organization-wide key {key}.", {
          kept,
          key: key.trim(),
        }),
    i18nT(
      "{count, plural, one {This dimension is removed and its keys move into the kept one: {removed}.} other {These dimensions are removed and their keys move into the kept one: {removed}.}}",
      { count: merged.length, removed: removed.join(", ") },
    ),
    i18nT(
      "Anyone who holds a key in any of these dimensions now holds the matching key in {name}. Because a record that required any of them now requires the combined key, a person who held only one of them can now see records that required the others.",
      { name: name.trim() },
    ),
    i18nT(
      "Every record, rule and grant that named one of these dimensions now names {name}.",
      { name: name.trim() },
    ),
  ];
  if (all.some((item) => item.kind === "marking")) {
    const sealed = all.reduce(
      (total, item) => total + item.sealed_key_count,
      0,
    );
    lines.push(
      sealed > 0
        ? i18nT(
            "Sealed markings stay sealed. When two labels with the same value merge and either is sealed, the sealed one is kept, so removing it still needs two people.",
          )
        : i18nT(
            "None of these labels is sealed. A label added later can still be sealed.",
          ),
    );
  }
  lines.push(
    i18nT(
      "Projects affected: {projects}. You need authority over every one of them.",
      {
        projects: projects.join(", "),
      },
    ),
    i18nT(
      "This cannot be undone from this screen. It is recorded in the audit log.",
    ),
  );
  return lines;
}

/** The outcome counts in plain language, leaving out anything that stayed at zero. */
export function resultLines(counts: UnifyCounts): string[] {
  const lines = [
    counts.keys_moved > 0
      ? i18nT(
          "{count, plural, one {# key moved into the combined dimension.} other {# keys moved into the combined dimension.}}",
          { count: counts.keys_moved },
        )
      : "",
    counts.keys_merged > 0
      ? i18nT(
          "{count, plural, one {# duplicate key merged with another.} other {# duplicate keys merged with others.}}",
          { count: counts.keys_merged },
        )
      : "",
    counts.tuples_rewritten > 0
      ? i18nT(
          "{count, plural, one {# record label updated.} other {# record labels updated.}}",
          { count: counts.tuples_rewritten },
        )
      : "",
    counts.grants_collapsed > 0
      ? i18nT(
          "{count, plural, one {# repeated grant folded into one.} other {# repeated grants folded into one.}}",
          { count: counts.grants_collapsed },
        )
      : "",
    counts.grants_rewritten > 0
      ? i18nT(
          "{count, plural, one {# grant updated.} other {# grants updated.}}",
          {
            count: counts.grants_rewritten,
          },
        )
      : "",
    counts.rules_rewritten > 0
      ? i18nT(
          "{count, plural, one {# rule updated.} other {# rules updated.}}",
          {
            count: counts.rules_rewritten,
          },
        )
      : "",
    counts.visibility_rows > 0
      ? i18nT(
          "{count, plural, one {# visibility entry recalculated.} other {# visibility entries recalculated.}}",
          { count: counts.visibility_rows },
        )
      : "",
  ].filter(Boolean);
  return lines.length > 0 ? lines : [i18nT("Nothing else needed to change.")];
}
