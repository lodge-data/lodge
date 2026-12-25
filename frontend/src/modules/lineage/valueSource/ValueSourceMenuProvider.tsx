import { lazy, Suspense, useEffect, type ReactNode } from "react";
import { listenForValueMenus } from "../../../../../sdks/typescript/src/value_refs";
import { ValueMenuContext } from "./valueMenuContext";
import { useValueMenuState } from "./useValueMenuState";

// Loaded on the first right-click, not with every page.
const ValueSourceMenu = lazy(() =>
  import("./ValueSourceMenu").then((module) => ({
    default: module.ValueSourceMenu,
  })),
);

/**
 * Hosts the value menu for this document: tagged values rendered here
 * (`data-lodge-entity` and friends, the same tags app code spreads with
 * `lodgeRef`) open it on right-click, and app frames open it through
 * `useValueMenu`. Untagged elements keep the browser menu.
 */
export function ValueSourceMenuProvider({ children }: { children: ReactNode }) {
  const { opened, open, close } = useValueMenuState();

  useEffect(
    () => listenForValueMenus(document, (request) => open(request)),
    [open],
  );

  return (
    <ValueMenuContext.Provider value={open}>
      {children}
      {opened ? (
        <Suspense fallback={null}>
          <ValueSourceMenu
            key={opened.key}
            request={opened.request}
            projectId={opened.projectId}
            onClose={close}
          />
        </Suspense>
      ) : null}
    </ValueMenuContext.Provider>
  );
}
