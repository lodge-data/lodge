/** The id shape every app-workspace bridge accepts; shared so the rule lives once. */
export const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const SAFE_KIND_PATTERN = /^[a-z][a-z0-9_]{0,63}$/;
const MAX_SELECTION = 50;

export interface AppRuntimeContext {
  active_entity_id?: string;
  selected_entity_ids?: string[];
  selected_relationship_ids?: string[];
  active_asset?: { kind: string; id: string };
  time_range?: { start: string; end: string };
}

export class AppRuntimeContextError extends Error {}

function objectValue(value: unknown, label: string): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new AppRuntimeContextError(`${label} must be an object.`);
  }
  return value as Record<string, unknown>;
}

function knownKeys(
  value: Record<string, unknown>,
  allowed: readonly string[],
  label: string,
): void {
  const accepted = new Set(allowed);
  for (const key of Object.keys(value)) {
    if (!accepted.has(key)) {
      throw new AppRuntimeContextError(`Unknown ${label} field: ${key}`);
    }
  }
}

function uuid(value: unknown, label: string): string {
  if (typeof value !== "string" || !UUID_PATTERN.test(value)) {
    throw new AppRuntimeContextError(`${label} must be a UUID.`);
  }
  return value;
}

function uuidList(value: unknown, label: string): string[] {
  if (!Array.isArray(value) || value.length > MAX_SELECTION) {
    throw new AppRuntimeContextError(
      `${label} must contain at most ${MAX_SELECTION} UUIDs.`,
    );
  }
  return [...new Set(value.map((item) => uuid(item, label)))];
}

function isoDate(value: unknown, label: string): string {
  if (
    typeof value !== "string" ||
    value.length > 64 ||
    !Number.isFinite(Date.parse(value))
  ) {
    throw new AppRuntimeContextError(`${label} must be an ISO 8601 date.`);
  }
  return value;
}

export function parseAppRuntimeContext(value: unknown): AppRuntimeContext {
  const source = objectValue(value, "context");
  knownKeys(
    source,
    [
      "activeEntityId",
      "selectedEntityIds",
      "selectedRelationshipIds",
      "activeAsset",
      "timeRange",
    ],
    "context",
  );
  const context: AppRuntimeContext = {};
  if (source.activeEntityId != null) {
    context.active_entity_id = uuid(source.activeEntityId, "activeEntityId");
  }
  if (source.selectedEntityIds != null) {
    context.selected_entity_ids = uuidList(
      source.selectedEntityIds,
      "selectedEntityIds",
    );
  }
  if (source.selectedRelationshipIds != null) {
    context.selected_relationship_ids = uuidList(
      source.selectedRelationshipIds,
      "selectedRelationshipIds",
    );
  }
  if (source.activeAsset != null) {
    const asset = objectValue(source.activeAsset, "activeAsset");
    knownKeys(asset, ["kind", "id"], "activeAsset");
    if (typeof asset.kind !== "string" || !SAFE_KIND_PATTERN.test(asset.kind)) {
      throw new AppRuntimeContextError(
        "activeAsset.kind is not a valid asset kind.",
      );
    }
    context.active_asset = {
      kind: asset.kind,
      id: uuid(asset.id, "activeAsset.id"),
    };
  }
  if (source.timeRange != null) {
    const range = objectValue(source.timeRange, "timeRange");
    knownKeys(range, ["start", "end"], "timeRange");
    const start = isoDate(range.start, "timeRange.start");
    const end = isoDate(range.end, "timeRange.end");
    if (Date.parse(start) > Date.parse(end)) {
      throw new AppRuntimeContextError(
        "timeRange.start must not be after timeRange.end.",
      );
    }
    context.time_range = { start, end };
  }
  return context;
}
