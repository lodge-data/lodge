// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { invalidateApiContext } from "@/api/readScope";
import { LibraryCreateActivity } from "./LibraryCreateActivity";
import { useLibraryCreateActivity, type StartCreate } from "./createActivity";

vi.mock("sonner", () => ({ toast: { custom: vi.fn(), dismiss: vi.fn() } }));

let root: Root;
let trayRoot: Root;
let host: HTMLDivElement;
let tray: HTMLDivElement;
let start: StartCreate;
function Capture() {
  start = useLibraryCreateActivity();
  return <button>Keep working</button>;
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function renderTray() {
  const render = vi.mocked(toast.custom).mock.calls.at(-1)?.[0];
  await act(async () => trayRoot.render(render?.("test") as ReactNode));
}
beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  history.replaceState(null, "", "/library");
  host = document.createElement("div");
  tray = document.createElement("div");
  document.body.append(host, tray);
  root = createRoot(host);
  trayRoot = createRoot(tray);
  await act(async () =>
    root.render(
      <LibraryCreateActivity>
        <Capture />
      </LibraryCreateActivity>,
    ),
  );
});
afterEach(async () => {
  await act(async () => {
    root.unmount();
    trayRoot.unmount();
  });
  host.remove();
  tray.remove();
});

it("keeps simultaneous creates visible, minimizes, and retains the full failure", async () => {
  const first = deferred<void>();
  const second = deferred<void>();
  await act(async () => {
    start("New document", () => first.promise);
    start("New pipeline", () => second.promise);
  });
  await renderTray();
  expect(tray.textContent).toContain("Creating 2 items");
  expect(host.querySelector("button")?.disabled).toBe(false);
  await act(async () =>
    tray
      .querySelector<HTMLButtonElement>('[aria-label="Minimize activity"]')!
      .click(),
  );
  expect(tray.querySelector("ul")).toBeNull();
  await act(async () =>
    tray
      .querySelector<HTMLButtonElement>('[aria-label="Expand activity"]')!
      .click(),
  );
  await act(async () => first.resolve());
  await act(async () =>
    second.reject(
      new Error("Destination is no longer available. Choose another folder."),
    ),
  );
  await renderTray();
  expect(tray.textContent).toContain("1 item failed");
  expect(tray.textContent).toContain("Created");
  expect(tray.querySelector('[role="alert"]')?.textContent).toBe(
    "Destination is no longer available. Choose another folder.",
  );
  await act(async () =>
    tray
      .querySelector<HTMLButtonElement>('[aria-label="Close activity"]')!
      .click(),
  );
  expect(toast.dismiss).toHaveBeenCalled();
});

it("opens saved items immediately but only retries opening when opening fails", async () => {
  const open = vi
    .fn()
    .mockRejectedValueOnce(new Error("Could not open the editor"));
  const create = vi.fn(async () => open);
  await act(async () => start("Document", create));
  await renderTray();
  expect(tray.textContent).toContain("Created");
  expect(tray.textContent).toContain("Could not open the editor");
  await act(async () =>
    [...tray.querySelectorAll("button")]
      .find((button) => button.textContent === "Open")!
      .click(),
  );
  expect(create).toHaveBeenCalledOnce();
  expect(open).toHaveBeenCalledTimes(2);
});

it.each(["route", "identity", "interaction", "scroll"])(
  "does not navigate away after the %s changes",
  async (change) => {
    const pending = deferred<() => void>();
    const open = vi.fn();
    await act(async () => start("Document", () => pending.promise));
    if (change === "route") history.pushState(null, "", "/another-page");
    else if (change === "identity") invalidateApiContext();
    else
      window.dispatchEvent(
        new Event(change === "scroll" ? "wheel" : "pointerdown"),
      );
    await act(async () => pending.resolve(open));
    await renderTray();
    expect(open).not.toHaveBeenCalled();
    expect(tray.textContent).toContain("Created");
    expect(tray.textContent).toContain("Open");
  },
);

it("drops the tray and ignores late navigation when the authenticated workspace unmounts", async () => {
  const pending = deferred<() => void>();
  const open = vi.fn();
  await act(async () => start("Private document", () => pending.promise));
  await act(async () => root.render(null));
  const updates = vi.mocked(toast.custom).mock.calls.length;
  await act(async () => pending.resolve(open));
  expect(open).not.toHaveBeenCalled();
  expect(toast.custom).toHaveBeenCalledTimes(updates);
  expect(toast.dismiss).toHaveBeenCalled();
});
