// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { libraryApi, type TransferJob } from "@/modules/library/api";
import { useLibraryTransfer } from "@/modules/library/useLibraryTransfer";

vi.mock("@/modules/library/api", () => ({ libraryApi: { transfer: vi.fn() } }));
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }));

let host: HTMLDivElement;
let root: Root;
const job = (id: string, label = id) =>
  ({ id, current_label: label }) as TransferJob;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.mocked(libraryApi.transfer).mockReset();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});
function Probe() {
  const [project, setProject] = useState("first");
  const { transfer, showTransfer, closeTransfer } = useLibraryTransfer(project);
  const location = useLocation();
  return (
    <>
      <output>{`${project}:${transfer?.current_label ?? "-"}:${location.search}`}</output>
      <button onClick={() => showTransfer(job("selected"))}>Open job</button>
      <button onClick={closeTransfer}>Close job</button>
      <button onClick={() => setProject("second")}>Switch project</button>
    </>
  );
}
async function mount(path = "/workspace") {
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <Probe />
      </MemoryRouter>,
    ),
  );
}
async function click(label: string) {
  await act(async () =>
    [...host.querySelectorAll("button")]
      .find((button) => button.textContent === label)!
      .click(),
  );
}
it("opens every job through its durable URL and clears the URL when closed", async () => {
  await mount();
  await click("Open job");
  expect(host.querySelector("output")!.textContent).toBe(
    "first:selected:?transfer=selected",
  );
  expect(libraryApi.transfer).not.toHaveBeenCalled();
  await click("Close job");
  expect(host.querySelector("output")!.textContent).toBe("first:-:");
});
it("aborts stale project reads and cannot show the previous project's response", async () => {
  const pending: {
    project: string;
    signal?: AbortSignal;
    resolve: (value: TransferJob) => void;
  }[] = [];
  vi.mocked(libraryApi.transfer).mockImplementation(
    (project, _id, signal) =>
      new Promise((resolve) => {
        pending.push({ project, signal, resolve });
      }),
  );
  await mount("/workspace?transfer=held");
  await click("Switch project");
  expect(pending.map((value) => value.project)).toEqual(["first", "second"]);
  expect(pending[0].signal?.aborted).toBe(true);
  await act(async () => pending[0].resolve(job("held", "private-first")));
  expect(host.querySelector("output")!.textContent).toBe(
    "second:-:?transfer=held",
  );
  await act(async () => pending[1].resolve(job("held", "current-second")));
  expect(host.querySelector("output")!.textContent).toBe(
    "second:current-second:?transfer=held",
  );
});
