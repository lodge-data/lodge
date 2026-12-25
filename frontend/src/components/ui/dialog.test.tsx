// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";

import { Dialog, DialogContent, DialogTitle } from "./dialog";

async function classesOf(className?: string): Promise<string[]> {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () =>
      root.render(
        <Dialog open>
          <DialogContent className={className} aria-describedby={undefined}>
            <DialogTitle>Sized</DialogTitle>
          </DialogContent>
        </Dialog>,
      ),
    );
    const dialog = document.querySelector('[role="dialog"]');
    if (!dialog) throw new Error("The dialog did not open");
    return dialog.className.split(/\s+/);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
}

describe("DialogContent size", () => {
  it("a caller's max width replaces the default at every screen width", async () => {
    const classes = await classesOf("max-w-5xl");
    expect(classes).toContain("max-w-5xl");
    expect(classes).not.toContain("max-w-lg");
    expect(classes.some((name: string) => name.startsWith("sm:max-w-"))).toBe(
      false,
    );
  });

  it("keeps a gutter on small screens and a default size", async () => {
    const classes = await classesOf();
    expect(classes).toContain("w-[calc(100%-2rem)]");
    expect(classes).toContain("max-w-lg");
  });
});
