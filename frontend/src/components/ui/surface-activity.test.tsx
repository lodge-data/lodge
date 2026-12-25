// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import { SurfaceActivityContext } from "./surface-activity";
import { Dialog, DialogContent, DialogTitle } from "./dialog";
it("suppresses an inactive tab's portalled dialog and restores it only in its owning tab", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = async (active: boolean) =>
    act(async () =>
      root.render(
        <SurfaceActivityContext.Provider value={active}>
          <Dialog open>
            <DialogContent aria-describedby={undefined}>
              <DialogTitle>Tab dialog</DialogTitle>
            </DialogContent>
          </Dialog>
        </SurfaceActivityContext.Provider>,
      ),
    );
  try {
    await render(true);
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    await render(false);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    await render(true);
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
