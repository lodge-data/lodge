// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ shouldAutoStartTour: vi.fn() }));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: "u1" } }),
}));
vi.mock("./tourStore", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./tourStore")>()),
  shouldAutoStartTour: mocks.shouldAutoStartTour,
}));
vi.mock("./ProductTour", () => ({ ProductTour: () => <p>Tour running</p> }));

const { ProductTourMount } = await import("./ProductTourMount");
const { startTour, stopTour, useHoldTour } = await import("./tourStore");

let setHeld: (held: boolean) => void = () => undefined;
function GuidingPage() {
  const [held, update] = useState(true);
  setHeld = update;
  useHoldTour(held);
  return null;
}

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.shouldAutoStartTour.mockReset().mockResolvedValue(true);
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  stopTour();
});

it("waits to start the tour until the guiding page is no longer showing", async () => {
  await act(async () =>
    root.render(
      <>
        <GuidingPage />
        <ProductTourMount projectId="p1" />
      </>,
    ),
  );
  expect(mocks.shouldAutoStartTour).toHaveBeenCalledWith("u1");
  expect(host.textContent).not.toContain("Tour running");

  await act(async () => setHeld(false));
  expect(host.textContent).toContain("Tour running");
});

it("pauses a running tour when the guiding page shows after it started", async () => {
  await act(async () => root.render(<ProductTourMount projectId="p1" />));
  expect(host.textContent).toContain("Tour running");
  await act(async () =>
    root.render(
      <>
        <GuidingPage />
        <ProductTourMount projectId="p1" />
      </>,
    ),
  );
  expect(host.textContent).not.toContain("Tour running");
  await act(async () => setHeld(false));
  expect(host.textContent).toContain("Tour running");
});

it("does not start a tour on release that nothing asked for", async () => {
  mocks.shouldAutoStartTour.mockResolvedValue(false);
  await act(async () =>
    root.render(
      <>
        <GuidingPage />
        <ProductTourMount projectId="p1" />
      </>,
    ),
  );
  await act(async () => setHeld(false));
  expect(host.textContent).not.toContain("Tour running");
  // A manual start still works.
  await act(async () => startTour());
  expect(host.textContent).toContain("Tour running");
});

it("starts the tour on first visit when no guiding page is showing", async () => {
  await act(async () => root.render(<ProductTourMount projectId="p1" />));
  expect(host.textContent).toContain("Tour running");
});
