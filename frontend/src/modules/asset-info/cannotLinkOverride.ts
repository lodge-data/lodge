/** A person's cannot-link a merge would break, as the merge API's 409 names it. */
export interface CannotLinkConflict {
  decision_id: string;
  entity_names: [string | null, string | null];
  decided_at: string | null;
  decision_note: string | null;
}

interface ProtectedCannotLinkDetail {
  code: "protected_cannot_link";
  conflicts: CannotLinkConflict[];
}

function isProtectedCannotLinkDetail(
  value: unknown,
): value is ProtectedCannotLinkDetail {
  return (
    typeof value === "object" &&
    value !== null &&
    (value as { code?: unknown }).code === "protected_cannot_link" &&
    Array.isArray((value as { conflicts?: unknown }).conflicts)
  );
}

/** The cannot-links a refused merge names, or ``null`` for any other error. */
export function cannotLinkConflicts(error: unknown): CannotLinkConflict[] | null {
  const detail = (error as { rawDetail?: unknown } | null)?.rawDetail;
  return isProtectedCannotLinkDetail(detail) ? detail.conflicts : null;
}

/**
 * One sentence per cannot-link: the two records, when it was decided, and why.
 * It always ends in terminal punctuation, so sentences join with a space.
 */
export function describeCannotLink(conflict: CannotLinkConflict): string {
  const [left, right] = conflict.entity_names;
  const pair = `${left ?? conflict.decision_id} / ${right ?? conflict.decision_id}`;
  const when = conflict.decided_at ? ` (${conflict.decided_at.slice(0, 10)})` : "";
  const note = conflict.decision_note?.trim() ? `: ${conflict.decision_note.trim()}` : "";
  const line = `${pair}${when}${note}`;
  return /[.!?]$/.test(line) ? line : `${line}.`;
}
