/**
 * A saved key named a different provider account than its login had.
 *
 * Every credential editor saves through one server path, which keeps the old
 * key and answers 409 ``login_identity_changed``, holding the new key until
 * its author confirms. The response handler announces each such refusal here,
 * once, and an app-level host shows the switch-account screen. The caller
 * still receives the error, so it stops as for any failed save.
 */

export const LOGIN_IDENTITY_CHANGED = "login_identity_changed";

/** The refusal as the server sends it. */
export interface LoginIdentityChanged {
  targetKind: "account" | "connector";
  targetId: string;
  connectorType: string;
  /** The account the new key belongs to. */
  newIdentity: string;
  /** The account the login reads as now. */
  oldIdentity: string;
  /** The held key, claimable once by the person who entered it. */
  pendingId: string | null;
}

type Listener = (change: LoginIdentityChanged) => void;

const listeners = new Set<Listener>();

/** The refusal a 409's detail describes, or null for any other detail. */
export function parseLoginIdentityChanged(detail: unknown): LoginIdentityChanged | null {
  if (!detail || typeof detail !== "object") return null;
  const value = detail as Record<string, unknown>;
  if (
    value.reason !== LOGIN_IDENTITY_CHANGED ||
    (value.target_kind !== "account" && value.target_kind !== "connector") ||
    typeof value.target_id !== "string" ||
    typeof value.connector_type !== "string" ||
    typeof value.new_identity !== "string" ||
    typeof value.old_identity !== "string"
  )
    return null;
  return {
    targetKind: value.target_kind,
    targetId: value.target_id,
    connectorType: value.connector_type,
    newIdentity: value.new_identity,
    oldIdentity: value.old_identity,
    pendingId: typeof value.pending_id === "string" ? value.pending_id : null,
  };
}

/** Tell the app's host about a refused key. */
export function announceLoginIdentityChanged(change: LoginIdentityChanged): void {
  for (const listener of listeners) listener(change);
}

/** Listen for refused keys; returns the unsubscribe function. */
export function onLoginIdentityChanged(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
