import { APP_PUBLISHING_SCOPES } from "@/lib/appPublishingScopes";

export const READ_SCOPES = [
  "read:projects",
  "read:documents",
  "read:entities",
  "read:apps",
  "read:resolution",
  "read:connectors",
  "read:pipelines",
  "read:models",
  "read:input_requests",
  "read:access",
];
export const OPERATOR_SCOPES = [
  ...READ_SCOPES,
  "write:projects",
  "write:branches",
  "write:documents",
  "write:entities",
  "write:apps",
  "write:resolution",
  "write:connectors",
  "write:pipelines",
  "write:models",
  "write:input_requests",
  "write:access",
];
// Merging into Main is never part of a preset: an operator grants it on purpose.
export const MERGE_SCOPE = "merge:branches";
export const PUBLIC_SCOPES = new Set([...OPERATOR_SCOPES, MERGE_SCOPE, ...APP_PUBLISHING_SCOPES]);

