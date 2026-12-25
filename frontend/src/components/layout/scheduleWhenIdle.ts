type IdleWindow = Pick<Window, "setTimeout" | "clearTimeout"> &
  Partial<Pick<Window, "requestIdleCallback" | "cancelIdleCallback">>;

/** Run `callback` once the browser is idle (or after a short delay where idle
 * callbacks are unavailable). Returns a function that cancels it. */
export function scheduleWhenIdle(
  callback: () => void,
  win: IdleWindow = window,
): () => void {
  if (typeof win.requestIdleCallback === "function") {
    const handle = win.requestIdleCallback(() => callback(), { timeout: 4000 });
    return () => win.cancelIdleCallback?.(handle);
  }
  const handle = win.setTimeout(callback, 2000);
  return () => win.clearTimeout(handle);
}
