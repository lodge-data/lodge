// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, expect, it } from "vitest";

import type { WelcomeStep } from "./model";
import { useStepHistory } from "./useStepHistory";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement;
let root: Root;
let record: (step: WelcomeStep, replace?: boolean) => void;

function Page({ start }: { start: WelcomeStep }) {
  const [step, setStep] = useState(start);
  const save = useStepHistory(step, setStep);
  record = (next, replace) => {
    setStep(next);
    save(next, replace);
  };
  return <p>{step}</p>;
}

function open(start: WelcomeStep, state: object = { from: "/setup" }) {
  const router = createMemoryRouter(
    [
      { path: "/setup", element: <p>setup</p> },
      { path: "/welcome", element: <Page start={start} /> },
    ],
    { initialEntries: ["/setup", { pathname: "/welcome", state }], initialIndex: 1 },
  );
  act(() => root.render(<RouterProvider router={router} />));
  return router;
}
const back = (router: ReturnType<typeof open>) =>
  act(async () => router.navigate(-1));

beforeEach(() => {
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(() => act(() => root.unmount()));

it("goes back one step at a time, then leaves", async () => {
  const router = open("pick");
  await act(async () => record("connect"));
  expect(host.textContent).toBe("connect");
  expect(router.state.location.state).toEqual({ from: "/setup", step: "connect" });
  await back(router);
  expect(host.textContent).toBe("pick");
  await back(router);
  expect(host.textContent).toBe("setup");
});

it("skips a step that was replaced", async () => {
  const router = open("pick");
  await act(async () => record("connect"));
  await act(async () => record("ask", true));
  await back(router);
  expect(host.textContent).toBe("pick");
});

it("starts from the saved step, not from an old entry", async () => {
  const router = open("connect", { step: "build" });
  await act(async () => undefined);
  expect(host.textContent).toBe("connect");
  expect(router.state.location.state).toEqual({ step: "connect" });
});
