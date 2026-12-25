export const AUTH_BOUNDARY_EVENT = "lodge:auth-boundary-changed";

export interface AuthBoundaryDetail {
  authenticated: boolean;
}

type AuthBoundaryListener = (authenticated: boolean) => void;

let latestAuthBoundary: boolean | null = null;
const authBoundaryListeners = new Set<AuthBoundaryListener>();

export function publishAuthBoundary(authenticated: boolean): void {
  if (latestAuthBoundary === authenticated) return;
  latestAuthBoundary = authenticated;
  for (const listener of authBoundaryListeners) listener(authenticated);
  if (typeof window === "undefined") return;
  window.dispatchEvent(
    new CustomEvent<AuthBoundaryDetail>(AUTH_BOUNDARY_EVENT, {
      detail: { authenticated },
    }),
  );
}

/** Subscribe to authentication changes and replay the latest known state.
 *
 * React runs child effects before parent effects. AuthProvider is nested below
 * I18nProvider, so a fire-and-forget DOM event can otherwise be published
 * before the locale provider starts listening. Replaying the module snapshot
 * makes that mount order deterministic without coupling either provider to the
 * other's React context. */
export function subscribeAuthBoundary(
  listener: AuthBoundaryListener,
): () => void {
  authBoundaryListeners.add(listener);
  if (latestAuthBoundary !== null) listener(latestAuthBoundary);
  return () => authBoundaryListeners.delete(listener);
}
