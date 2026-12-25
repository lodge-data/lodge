import { useLatest } from "@/hooks/useLatest";
import { Suspense, useMemo } from "react";
import {
  Router,
  Routes,
  Route,
  createPath,
  UNSAFE_LocationContext,
  UNSAFE_RouteContext,
  type Navigator,
  type To,
} from "react-router-dom";
import { assetPageRoutes, type AssetPageTab } from "./assetPageRoutes";
import { AppNavigationHistoryProvider } from "@/modules/navigation/AppNavigationHistory";
import { AssetTabContext } from "./AssetTabContext";

const toHref = (to: To) => (typeof to === "string" ? to : createPath(to));

export function AssetPageRouter({
  page,
  onNavigate,
  onBack,
  setTitle,
}: {
  page: AssetPageTab;
  /** ``replace`` gives the page's own tab slot to ``href``. ``state`` is the
   * history state the page navigated with; it reaches the application router
   * when ``href`` leaves the tab. */
  onNavigate: (href: string, replace: boolean, state: unknown) => void;
  onBack: () => void;
  setTitle: (title: string) => void;
}) {
  const navigateRef = useLatest(onNavigate);
  const backRef = useLatest(onBack);
  const navigator = useMemo<Navigator>(
    () => ({
      createHref: toHref,
      push: (to, state) => navigateRef.current(toHref(to), false, state),
      replace: (to, state) => navigateRef.current(toHref(to), true, state),
      go: () => backRef.current(),
    }),
    [backRef, navigateRef],
  );
  return (
    <AssetTabContext.Provider value={setTitle}>
      {/* Each asset tab owns a route location; only the explicit asset routes
          below can render here. The surrounding application router stays put. */}
      <UNSAFE_RouteContext.Provider
        value={{ outlet: null, matches: [], isDataRoute: false }}
      >
        <UNSAFE_LocationContext.Provider value={null!}>
          <Router navigator={navigator} location={page.href}>
            <AppNavigationHistoryProvider storageKey={null}>
              <Suspense fallback={<div className="h-full" aria-busy="true" />}>
                <Routes>
                  {assetPageRoutes.map((route) => (
                    <Route
                      key={route.path}
                      path={route.path}
                      element={route.element}
                    />
                  ))}
                </Routes>
              </Suspense>
            </AppNavigationHistoryProvider>
          </Router>
        </UNSAFE_LocationContext.Provider>
      </UNSAFE_RouteContext.Provider>
    </AssetTabContext.Provider>
  );
}
