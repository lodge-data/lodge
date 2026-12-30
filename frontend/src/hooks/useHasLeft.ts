import { useCallback, useContext } from "react";
import { UNSAFE_NavigationContext, useLocation, type Location } from "react-router-dom";

/** Whether the person has already gone to another page while this one is still
 * on screen, which happens while the next page's code loads. A late redirect
 * from here would then pull them back, so check this before one.
 *
 * ``useLocation`` is the page on screen. The router's history is where the
 * address already is; React Router has no public hook for it. */
export function useHasLeft(): () => boolean {
  const { pathname } = useLocation();
  const history = useContext(UNSAFE_NavigationContext).navigator as { location?: Location };
  return useCallback(
    () => history.location !== undefined && history.location.pathname !== pathname,
    [history, pathname],
  );
}
