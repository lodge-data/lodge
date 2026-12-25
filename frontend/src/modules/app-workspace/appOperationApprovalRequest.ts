type JsonObject = Record<string, unknown>;

/** An operation creation whose approval, if any, the host presents. A call
 * made with `approval: "app"` is excluded: that app shows its own decision UI
 * and approves or rejects through the SDK. */
function isHostReviewedCreation(rawArgs: unknown): rawArgs is JsonObject {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs)) {
    return false;
  }
  const request = rawArgs as JsonObject;
  return (
    request.method === "POST" &&
    request.path === "/ontology/operation-runs" &&
    request.approval !== "app"
  );
}

function pendingRunId(value: unknown): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const run = value as JsonObject;
  return (run.status === "pending_approval" || run.status === "pending_output_review") && typeof run.id === "string"
    ? run.id
    : null;
}

/** A successful operation creation that needs a human decision. */
export function createdPendingOperationRunId(
  rawArgs: unknown,
  result: unknown,
): string | null {
  return isHostReviewedCreation(rawArgs) ? pendingRunId(result) : null;
}

/** The server includes an already-open run when it rejects a duplicate
 * creation. Surface that existing request instead of making the operator
 * leave the app to find it. */
export function existingPendingOperationRunId(
  rawArgs: unknown,
  details: unknown,
): string | null {
  if (
    !isHostReviewedCreation(rawArgs) ||
    !details ||
    typeof details !== "object" ||
    Array.isArray(details)
  ) {
    return null;
  }
  return pendingRunId((details as JsonObject).existingRun);
}
