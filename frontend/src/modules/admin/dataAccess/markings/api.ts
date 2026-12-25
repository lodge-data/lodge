import { defineSourceText as i18nT } from "@/lib/i18n";
import { apiFetch } from "@/api/client";
import { accessControlRequest } from "../../accessControlApi";
import type { AccessContext, AccessKey, Definition } from "../api";

export type HolderKind = "user" | "group" | "role";
export type Operation = NonNullable<Definition["operations"]>[number];
export interface Marking extends AccessKey {
  project_id: string;
  project_name: string;
  dimension_name?: string;
  default_operations: Operation[];
  category?: string | null;
  description?: string | null;
  version?: number;
  propagates?: boolean;
  caller: { may_grant: boolean; may_assign: boolean; may_remove: boolean };
}
export interface Principal {
  id: string;
  name: string;
  email?: string | null;
}
export const keyPath = (key: string) => `/markings/${encodeURIComponent(key)}`;
export function markingRequest<T>(
  tenantId: string | null,
  path: string,
  method = "GET",
  body?: unknown,
) {
  return apiFetch<T>(
    `/admin/access/markings${path}`,
    accessControlRequest(tenantId, {
      method,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    }),
  );
}
export const markingContext = (
  marking: Marking,
  tenantId: string | null,
): AccessContext => ({
  projectId: marking.project_id,
  tenantId,
});

export const operations: Operation[] = [
  "read",
  "write",
  "export",
  "embed",
  "agent",
  "aggregate",
];
export const operationName = (value: Operation) =>
  ({
    read: i18nT("View"),
    write: i18nT("Edit"),
    export: i18nT("Export"),
    embed: i18nT("Public embeds"),
    agent: i18nT("AI access"),
    aggregate: i18nT("Aggregate"),
  })[value];
