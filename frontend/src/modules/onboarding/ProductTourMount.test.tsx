// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ shouldAutoStartTour: vi.fn(), userId: "u1" }));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: mocks.userId } }),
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
  mocks.userId = "u1";
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  stopTour();
});

function App({ guiding = false }: { guiding?: boolean }) {
  const { pathname, state } = useLocation();
  return (
    <>
      {guiding ? <GuidingPage /> : null}
      <ProductTourMount projectId="p1" />
      <p>
        At {pathname}, back to {String((state as { from?: string } | null)?.from)}
      </p>
    </>
  );
}
const open = (guiding = false) =>
  act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p1/workspace?tab=apps"]}>
        <App guiding={guiding} />
      </MemoryRouter>,
    ),
  );

it("opens guided setup on a person's first visit, and remembers where they were headed", async () => {
  await open();
  expect(mocks.shouldAutoStartTour).toHaveBeenCalledWith("u1");
  expect(host.textContent).toContain(
    "At /projects/p1/welcome, back to /projects/p1/workspace?tab=apps",
  );
  expect(host.textContent).not.toContain("Tour running");
});

it("opens guided setup again when the page underneath redirects first", async () => {
  // The page load remembers who it already welcomed.
  mocks.userId = "u2";
  let redirect: (to: string) => void = () => undefined;
  function PageUnderneath() {
    const navigate = useNavigate();
    redirect = (to) => navigate(to, { replace: true });
    return null;
  }
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p1/setup"]}>
        <PageUnderneath />
        <App />
      </MemoryRouter>,
    ),
  );
  await act(async () => redirect("/projects/p1/research?page=setup"));
  expect(host.textContent).toContain(
    "At /projects/p1/welcome, back to /projects/p1/research?page=setup",
  );
});

it("leaves a returning person where they are, and starts the tour when they ask", async () => {
  mocks.shouldAutoStartTour.mockResolvedValue(false);
  await open();
  expect(host.textContent).toContain("At /projects/p1/workspace,");
  expect(host.textContent).not.toContain("Tour running");
  await act(async () => startTour());
  expect(host.textContent).toContain("Tour running");
});

it("pauses a running tour while a guiding page is showing", async () => {
  mocks.shouldAutoStartTour.mockResolvedValue(false);
  await open();
  await act(async () => startTour());
  await open(true);
  expect(host.textContent).not.toContain("Tour running");
  await act(async () => setHeld(false));
  expect(host.textContent).toContain("Tour running");
});
