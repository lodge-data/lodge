/**
 * Decide whether a window may be handed an embedded-network bridge port.
 *
 * The port carries authenticated project API access, so the only sender worth
 * trusting is the Lodge renderer nested inside the app preview. Origin cannot
 * decide this: both the app document and the renderer are sandboxed into
 * opaque origins, so `event.origin` is "null" for either of them. Window
 * identity can. The app document runs generated code we do not trust and must
 * never receive a port; a child frame of it can only be the renderer, because
 * the app preview CSP pins `frame-src` to `/app-network-embed-host.html` and
 * every sandboxed frame gets its own opaque origin, so the app cannot script
 * into the child to read the port back out.
 */
export function isEmbeddedRendererWindow(
  source: MessageEventSource | null,
  appWindow: Window | null | undefined,
): source is Window {
  if (!source || !appWindow || source === appWindow) return false;
  for (let index = 0; index < appWindow.length; index += 1) {
    if (appWindow[index] === source) return true;
  }
  return false;
}
