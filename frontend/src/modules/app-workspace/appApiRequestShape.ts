import { AppApiRequestError } from "./appApiErrors";

// The shape checks the host applies to an app's API request before routing
// it: the query an app may send, and which JSON reads stay encoded across the
// bridge. Kept apart from the route allowlist in appApiProxyBridge.

type JsonObject = Record<string, unknown>;

const MAX_QUERY_KEYS = 32;
const MAX_QUERY_VALUES = 64;
const MAX_QUERY_VALUE_LENGTH = 2_000;

function invalid(message: string): never {
  throw new AppApiRequestError(message);
}

function compactSummaryBody(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const history = (value as JsonObject).history_summary;
  return (
    !!history &&
    typeof history === "object" &&
    !Array.isArray(history) &&
    ((history as JsonObject).wire_format === "compact" ||
      (history as JsonObject).wire_format === "columnar")
  );
}

/** Keep only explicitly bounded, high-volume JSON reads encoded across the host bridge. */
export function isRawJsonApiRequest(method: string, rawArgs: unknown): boolean {
  if (method !== "api" || !rawArgs || typeof rawArgs !== "object") return false;
  const request = rawArgs as JsonObject;
  const compactSummary =
    request.method === "POST" &&
    request.path === "/ontology/entities/timeseries-snapshot/batch" &&
    compactSummaryBody(request.body);
  const query = request.query;
  const projectedSnapshotPage =
    (request.method === "GET" || request.method === "POST") &&
    request.path === "/ontology/entities/page" &&
    !!query &&
    typeof query === "object" &&
    !Array.isArray(query) &&
    Array.isArray((query as JsonObject).fields) &&
    typeof (query as JsonObject).snapshot_as_of === "string";
  return compactSummary || projectedSnapshotPage;
}

export function queryParams(
  projectId: string,
  value: unknown,
): URLSearchParams {
  const params = new URLSearchParams();
  if (value != null) {
    if (typeof value !== "object" || Array.isArray(value))
      invalid("api query must be an object.");
    const entries = Object.entries(value as JsonObject);
    if (entries.length > MAX_QUERY_KEYS)
      invalid("api query has too many keys.");
    let count = 0;
    for (const [key, raw] of entries) {
      if (raw === undefined || raw === null || key === "project_id") continue;
      const values = Array.isArray(raw) ? raw : [raw];
      for (const item of values) {
        if (
          typeof item !== "string" &&
          typeof item !== "number" &&
          typeof item !== "boolean"
        ) {
          invalid(`api query value for ${key} is not valid.`);
        }
        const text = String(item);
        if (
          text.length > MAX_QUERY_VALUE_LENGTH ||
          ++count > MAX_QUERY_VALUES
        ) {
          invalid("api query is too large.");
        }
        params.append(key, text);
      }
    }
  }
  params.set("project_id", projectId);
  return params;
}
