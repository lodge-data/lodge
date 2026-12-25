// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it } from "vitest";
import { useLibraryLayout } from "./useLibraryLayout";
let root: Root, host: HTMLDivElement;
function Harness({ apps }: { apps: boolean }) {
  const { grid, toggleGrid } = useLibraryLayout(apps);
  return <button onClick={toggleGrid}>{grid ? "Grid" : "List"}</button>;
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  localStorage.clear();
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
});
it("defaults Apps to thumbnails and keeps file and Apps choices independent across collection switches", async () => {
  await act(async () => root.render(<Harness apps={false} />));
  expect(host.textContent).toBe("List");
  await act(async () => root.render(<Harness apps />));
  expect(host.textContent).toBe("Grid");
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toBe("List");
  expect(localStorage.getItem("lodge.library.apps.layout")).toBe("list");
  expect(localStorage.getItem("lodge.library.layout")).toBeNull();
  await act(async () => root.render(<Harness apps={false} />));
  await act(async () => host.querySelector("button")!.click());
  expect(host.textContent).toBe("Grid");
  await act(async () => root.render(<Harness apps />));
  expect(host.textContent).toBe("List");
});
