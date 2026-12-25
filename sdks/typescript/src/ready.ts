/**
 * Tell Lodge a screen of your app is ready for use.
 *
 * Inside App Workspace the host records the time from your app starting to
 * this call under `screen`, so operators can see how long each screen takes to
 * become usable for real visitors. Call it once the screen shows its data,
 * for example after the first list has rendered.
 *
 * `screen` is a fixed label such as "Roster" or "Game detail": letters,
 * digits, spaces and `_ . : / -`, up to 48 characters. Do not put ids, names
 * or other per-visitor values in it; a label that looks like an identifier is
 * recorded as "unnamed". Everywhere outside the workspace host (an external
 * app using the HTTP client, a test, a build step) this does nothing.
 */
export function markReady(screen: string): void {
  const hook = (globalThis as { __lodgeMarkReady?: unknown }).__lodgeMarkReady;
  if (typeof hook === "function") hook(screen);
}
