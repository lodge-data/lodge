// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useOntologyStudioWorkspace } from "./useOntologyStudioWorkspace";
import type { OntologyWorkspaceRead } from "./api";
const mocks = vi.hoisted(() => ({ read: vi.fn(), scope: 0 }));
vi.mock("./api", () => ({ fetchOntologyWorkspace: mocks.read }));
vi.mock("@/api/readScope", () => ({ apiContextScope: () => mocks.scope }));
let root: Root;
let state: ReturnType<typeof useOntologyStudioWorkspace>;
const push = vi.fn();
function Harness() {
  state = useOntologyStudioWorkspace("studio", push);
  return null;
}
const row = {
  id: "studio",
  project_id: "project",
  name: "Studio",
} as OntologyWorkspaceRead;
let reads: {
  signal: AbortSignal;
  resolve: (row: OntologyWorkspaceRead) => void;
  reject: (error: Error) => void;
}[];
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  mocks.scope = 0;
  reads = [];
  mocks.read.mockImplementation(
    (_: string, signal: AbortSignal) =>
      new Promise((resolve, reject) => reads.push({ signal, resolve, reject })),
  );
  root = createRoot(document.createElement("div"));
});
afterEach(async () => act(async () => root.unmount()));
it("cancels a superseded read and ignores its result after the current read succeeds", async () => {
  await act(async () => root.render(<Harness />));
  expect(state.loading).toBe(true);
  let reload: Promise<void>;
  act(() => {
    reload = state.load();
  });
  expect(reads[0].signal.aborted).toBe(true);
  await act(async () => {
    reads[1].resolve(row);
    await reload!;
  });
  await act(async () => reads[0].resolve({ ...row, name: "Old" }));
  expect(state.workspace?.name).toBe("Studio");
  expect(state.loading).toBe(false);
  expect(push).toHaveBeenCalledTimes(1);
});
it("does not admit a response from an obsolete authorization or branch context", async () => {
  await act(async () => root.render(<Harness />));
  mocks.scope++;
  await act(async () => reads[0].resolve(row));
  expect(state.workspace).toBeNull();
  expect(push).not.toHaveBeenCalled();
});
it("shows an admission error without data and aborts its request on unmount", async () => {
  await act(async () => root.render(<Harness />));
  await act(async () => reads[0].reject(new Error("Access denied")));
  expect(state.error).toBe("Access denied");
  expect(state.workspace).toBeNull();
  expect(state.loading).toBe(false);
  await act(async () => root.unmount());
  expect(reads[0].signal.aborted).toBe(true);
});

it("ignores an obsolete context's late error as well as its data", async () => {
  await act(async () => root.render(<Harness />));
  mocks.scope++;
  await act(async () => reads[0].reject(new Error("Old context error")));
  expect(state.error).toBeNull();
  expect(state.workspace).toBeNull();
  expect(push).not.toHaveBeenCalled();
});
