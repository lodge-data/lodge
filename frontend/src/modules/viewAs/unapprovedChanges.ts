/** The admin page that holds persona checks, where its waiting count shows in navigation. */
export const ACCESS_CONTROL_PATH = "/admin/access-control";

/** The changes tab of access control, opened on one project. */
export function accessChangesPath(projectId: string): string {
  return `${ACCESS_CONTROL_PATH}?project=${encodeURIComponent(projectId)}&tab=changes`;
}

/** The persona checks tab of access control, opened on one project. */
export function personaChecksPath(projectId: string): string {
  return `${ACCESS_CONTROL_PATH}?project=${encodeURIComponent(projectId)}&tab=persona-checks`;
}

export function rulesPath(projectId: string): string {
  return `${ACCESS_CONTROL_PATH}?project=${encodeURIComponent(projectId)}&tab=rules`;
}

/**
 * What a person needs to review and accept these changes: `access.check` to
 * read the check and `access.rules.write` to accept. Mirrors the server's
 * `REVIEW_CAPABILITIES` (check_attention.py), which also decides the counts.
 */
export const REVIEW_CAPABILITIES = ["access.check", "access.rules.write"] as const;

/**
 * Sent on window whenever the persona checks tab reads a changed check or
 * accepts changes, so the counts in the tab label and admin navigation refresh.
 */
export const PERSONA_CHECK_CHANGED_EVENT = "lodge:persona-check-changed";
