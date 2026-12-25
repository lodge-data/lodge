export function worldSnapshotId(
  result: Record<string, unknown> | undefined,
): string | null {
  const direct = asNonemptyString(result?.world_snapshot_id);
  if (direct) return direct;

  const resourceTask = asRecord(result?.resource_task);
  if (!resourceTask) return null;
  for (const outcome of Object.values(resourceTask)) {
    const value = asNonemptyString(asRecord(outcome)?.world_snapshot_id);
    if (value) return value;
  }
  return null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asNonemptyString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}
