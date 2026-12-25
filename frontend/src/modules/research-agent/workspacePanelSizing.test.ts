import { describe, expect, it, vi } from "vitest";

import {
  applyWorkspaceOpenSize,
  isWorkspacePanelOpen,
  openWorkspacePanel,
  scrollLeftToReveal,
} from "./workspacePanelSizing";

/** A handle that behaves like a registered react-resizable-panels panel:
 *  collapsible to 0%, min 25%, and resolving "70%" against the group. */
function registeredPanel(initialPercent: number) {
  let percent = initialPercent;
  return {
    get percent() {
      return percent;
    },
    isCollapsed: vi.fn(() => percent === 0),
    expand: vi.fn(() => {
      if (percent === 0) percent = 25;
    }),
    getSize: vi.fn(() => ({ asPercentage: percent, inPixels: percent * 10 })),
    resize: vi.fn((size: string | number) => {
      percent = Number.parseFloat(String(size));
    }),
  };
}

/** The handle the library hands out before the panel registers with its
 *  group: not collapsed, 0%, and every write is a no-op. */
function preRegistrationStub() {
  return {
    isCollapsed: vi.fn(() => false),
    expand: vi.fn(),
    getSize: vi.fn(() => ({ asPercentage: 0, inPixels: 0 })),
    resize: vi.fn(),
  };
}

/** A handle whose group has not mounted: every read throws. */
function unmountedGroupPanel() {
  const fail = () => {
    throw new Error("Group workspace-group not found");
  };
  return {
    isCollapsed: vi.fn(fail),
    expand: vi.fn(fail),
    getSize: vi.fn(fail),
    resize: vi.fn(fail),
  };
}

describe("isWorkspacePanelOpen", () => {
  it("is open at the open size", () => {
    expect(isWorkspacePanelOpen(registeredPanel(70))).toBe(true);
  });

  it("is not open when collapsed or at another size", () => {
    expect(isWorkspacePanelOpen(registeredPanel(0))).toBe(false);
    expect(isWorkspacePanelOpen(registeredPanel(1))).toBe(false);
  });

  it("does not mistake the pre-registration stub for an open panel", () => {
    expect(isWorkspacePanelOpen(preRegistrationStub())).toBe(false);
  });

  it("reads a panel whose group has not mounted as not open instead of throwing", () => {
    expect(isWorkspacePanelOpen(unmountedGroupPanel())).toBe(false);
  });
});

describe("applyWorkspaceOpenSize", () => {
  it("expands a collapsed panel and resizes it to the open size", () => {
    const panel = registeredPanel(0);

    expect(applyWorkspaceOpenSize(panel, 1250)).toBe(true);
    expect(panel.expand).toHaveBeenCalledTimes(1);
    expect(panel.resize).toHaveBeenCalledWith("70%");
    expect(panel.percent).toBe(70);
  });

  it("leaves an already-open panel alone", () => {
    const panel = registeredPanel(70);

    expect(applyWorkspaceOpenSize(panel, 1250)).toBe(true);
    expect(panel.expand).not.toHaveBeenCalled();
    expect(panel.resize).not.toHaveBeenCalled();
  });

  it("writes nothing while the group has no width, so the caller retries", () => {
    const panel = registeredPanel(0);

    expect(applyWorkspaceOpenSize(panel, 0)).toBe(false);
    expect(panel.expand).not.toHaveBeenCalled();
    expect(panel.resize).not.toHaveBeenCalled();
    expect(panel.percent).toBe(0);
  });

  it("reports a write the stub swallowed as not applied", () => {
    // The old auto-size wrote once into this stub and never checked again,
    // which left a reloaded pane at 0% with its tabs rendered.
    const stub = preRegistrationStub();

    expect(applyWorkspaceOpenSize(stub, 1250)).toBe(false);
    expect(stub.resize).toHaveBeenCalledWith("70%");
  });

  it("reports a panel whose group has not mounted as not applied", () => {
    expect(applyWorkspaceOpenSize(unmountedGroupPanel(), 1250)).toBe(false);
  });
});

describe("openWorkspacePanel", () => {
  const group = (clientWidth: number) => ({ clientWidth }) as HTMLElement;

  it("flags the animation only for a write that happens", () => {
    const panel = registeredPanel(0);
    const beforeWrite = vi.fn();

    expect(openWorkspacePanel(panel, group(1250), beforeWrite)).toBe(true);
    expect(beforeWrite).toHaveBeenCalledTimes(1);
    expect(panel.percent).toBe(70);
  });

  it("does nothing to a pane that is already open", () => {
    const panel = registeredPanel(70);
    const beforeWrite = vi.fn();

    expect(openWorkspacePanel(panel, group(1250), beforeWrite)).toBe(true);
    expect(beforeWrite).not.toHaveBeenCalled();
    expect(panel.resize).not.toHaveBeenCalled();
  });

  it("waits for a group that has not been laid out", () => {
    const panel = registeredPanel(0);
    const beforeWrite = vi.fn();

    expect(openWorkspacePanel(panel, group(0), beforeWrite)).toBe(false);
    expect(openWorkspacePanel(panel, null, beforeWrite)).toBe(false);
    expect(beforeWrite).not.toHaveBeenCalled();
    expect(panel.resize).not.toHaveBeenCalled();
  });
});

describe("scrollLeftToReveal", () => {
  const strip = (scrollLeft: number) => ({ scrollLeft, clientWidth: 400 });

  it("keeps the scroll position when the tab is already in view", () => {
    expect(
      scrollLeftToReveal(strip(0), { offsetLeft: 120, offsetWidth: 120 }),
    ).toBe(0);
    expect(
      scrollLeftToReveal(strip(100), { offsetLeft: 240, offsetWidth: 120 }),
    ).toBe(100);
  });

  it("scrolls back to a tab that sits left of the view", () => {
    // The reported state: strip scrolled to its end, only "+" visible.
    expect(
      scrollLeftToReveal(strip(480), { offsetLeft: 0, offsetWidth: 120 }),
    ).toBe(0);
    expect(
      scrollLeftToReveal(strip(480), { offsetLeft: 240, offsetWidth: 120 }),
    ).toBe(240);
  });

  it("scrolls just far enough to show a tab right of the view", () => {
    expect(
      scrollLeftToReveal(strip(0), { offsetLeft: 360, offsetWidth: 120 }),
    ).toBe(80);
  });

  it("aligns the start of a tab wider than the view so its label shows", () => {
    expect(
      scrollLeftToReveal(
        { scrollLeft: 50, clientWidth: 100 },
        { offsetLeft: 120, offsetWidth: 120 },
      ),
    ).toBe(120);
  });
});

it("leaves a full-width workspace intact when chat starts collapsed", () => {
  const panel = registeredPanel(100);
  const beforeWrite = vi.fn();
  expect(
    openWorkspacePanel(
      panel,
      { clientWidth: 1250 } as HTMLElement,
      beforeWrite,
      "100%",
    ),
  ).toBe(true);
  expect(panel.resize).not.toHaveBeenCalled();
  expect(beforeWrite).not.toHaveBeenCalled();
});
