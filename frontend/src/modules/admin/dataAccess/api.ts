import { defineSourceText as i18nT } from "@/lib/i18n";
import { apiFetch } from "@/api/client";
import { accessControlRequest } from "../accessControlApi";

export interface AccessContext {
  projectId: string;
  tenantId: string | null;
}
export interface Named {
  id: string;
  name: string;
  key?: string;
}
export interface Dimension extends Named {
  kind: "scope" | "marking";
  key: string;
  key_count: number;
  case_sensitive?: boolean;
  /** Shared by name across the organization rather than private to one project. */
  tenant_wide?: boolean;
  /** The organization-wide key of a tenant-wide dimension. */
  tenant_key?: string | null;
  administering_project_id?: string;
  /** How many projects use the dimension. */
  project_count?: number;
}
/** The record a key made from a record id stands for, named as it reads today. */
export interface KeyRecord {
  record_id: string;
  label: string;
  state: "current" | "archived" | "merged" | "unavailable";
  merged_into: string | null;
}
export interface AccessKey extends Named {
  dimension_id: string;
  value: string;
  sealed: boolean;
  record?: KeyRecord | null;
}
export interface FieldOptions {
  properties: (Named & { values?: (string | number | boolean)[] })[];
  record_types: Named[];
  relationships: Named[];
}
export interface Options {
  field_options?: FieldOptions;
  users: Named[];
  groups: Named[];
  roles: Named[];
  guests: Named[];
  service_accounts: Named[];
  identity_namespaces: Named[];
  asset_kinds: Named[];
  capabilities: Named[];
}
export interface Predicate {
  path: string[];
  operator: "equals" | "in" | "not_in" | "exists";
  values: (string | number | boolean)[];
}
export interface Step {
  domain: "entity" | "lineage";
  relationship_type: string;
  direction: "outgoing" | "incoming";
}
export interface Values {
  source:
    | "constant"
    | "field"
    | "record_id"
    | "claim"
    | "related"
    | "identifier"
    | "alternatives";
  identity_namespace?: string | null;
  key_prefix?: string;
  namespace_id?: string;
  any_of?: { all_of: Values[]; match?: "all" | "any" }[];
  values?: (string | number | boolean)[];
  path?: string[] | Step[];
  value?: Values;
}
export interface Scope {
  dimension_id: string;
  values?: Values;
  whole_dimension?: boolean;
  match?: "all" | "any";
}
export interface Definition {
  kind: "classification" | "grant";
  target?: "record" | "table_rows";
  table_id?: string | null;
  selector: {
    asset_kinds?: string[];
    entity_types?: string[];
    conditions?: Predicate[];
    source?:
      | "direct"
      | "role"
      | "group"
      | "claim"
      | "linked_entity"
      | "capability";
    principal_kind?: string | null;
    principal_id?: string | null;
    selector_id?: string | null;
    claim_condition?: Predicate | null;
    role_scope?: "effective" | "project";
    required_capability?: string | null;
  };
  operations?: (
    | "read"
    | "write"
    | "export"
    | "embed"
    | "agent"
    | "aggregate"
  )[];
  scopes: Scope[];
  markings?: string[];
  clearances?: string[];
  properties?: string[];
}
export interface Job {
  id: string;
  kind: string;
  status: string;
  processed: number;
  total?: number;
  rule_id?: string;
  rule_name?: string;
  error?: string;
  result?: Record<string, unknown>;
}
export interface SharedItem {
  kind: string;
  kind_label: string;
  id: string;
  /** Null when the item is gone or the reader cannot open it. */
  name: string | null;
}
export interface SavedRule extends Named {
  managed_for?: string | null;
  /** The item a sharing rule opens; null for every other rule. */
  shared_item?: SharedItem | null;
  kind: string;
  definition: Definition;
  enabled: boolean;
  version: number;
  applied_version: number;
  application: Job | null;
}
export interface Authority {
  id: string;
  dimension_id: string;
  key_id: string | null;
  holder_kind: string;
  holder_id: string;
  holder_name: string;
  may_grant: boolean;
  may_assign: boolean;
  may_remove: boolean;
}

export function accessRequest<T>(
  context: AccessContext,
  suffix: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  return apiFetch<T>(
    `/admin/access/projects/${encodeURIComponent(context.projectId)}${suffix}`,
    accessControlRequest(context.tenantId, {
      method,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    }),
  );
}
export const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : i18nT("Access request failed");
export const tokens = (value: string) =>
  value
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean);
