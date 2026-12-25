/**
 * The in-app path to come back to after sign-in: path and query only, and only
 * a same-origin path, so crafted router state cannot become an open redirect.
 * The query is kept so a flow such as an app authorization survives sign-in.
 */
export function sameOriginReturnPath(pathname: string, search: string): string {
  if (!pathname || !pathname.startsWith("/") || pathname.startsWith("//")) {
    return "/";
  }
  return `${pathname}${search}`;
}
