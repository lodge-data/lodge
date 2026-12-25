// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const update = vi.hoisted(() => vi.fn());
vi.mock("@/api/client", () => ({ apiFetch }));
vi.mock("./appPublication", () => ({
  updatePublicAppEvidenceDocuments: update,
}));

import { PublishedAppEvidenceDocuments } from "./PublicAppEvidenceDocuments";

let root: Root;
let node: HTMLDivElement;
async function mount(element: React.ReactElement) {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  node = document.createElement("div");
  document.body.append(node);
  root = createRoot(node);
  await act(async () => root.render(element));
}
const boxes = () => [
  ...node.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'),
];
const button = (label: string) =>
  [...node.querySelectorAll("button")].find((b) => b.textContent === label);

/** Answer ``/documents`` listings from a per-project table of documents. */
function listing(byProject: Record<string, { id: string; title: string }[]>) {
  apiFetch.mockImplementation(async (path: string) => {
    const params = new URL(path, "http://lodge.test").searchParams;
    const all = byProject[params.get("project_id") ?? ""] ?? [];
    const offset = Number(params.get("offset"));
    return all.slice(offset, offset + Number(params.get("limit")));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  node?.remove();
  vi.unstubAllGlobals();
});

it("lists every document of the app's projects, past the first page", async () => {
  const many = Array.from({ length: 205 }, (_, i) => ({
    id: `h${i}`,
    title: `Home ${i}`,
  }));
  listing({ home: many, src: [{ id: "s1", title: "Source plat" }] });
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home", "src"]}
      released={[]}
      onSaved={vi.fn()}
    />,
  );
  expect(boxes()).toHaveLength(206);
  expect(node.textContent).toContain("Home 204");
  expect(node.textContent).toContain("Source plat");
  expect(node.textContent).toContain("0 of 206 documents released");
  const offsets = apiFetch.mock.calls.map(([path]) => path as string);
  expect(offsets.some((path) => path.includes("offset=200"))).toBe(true);
});

it("shows whether each saved document reaches viewers", async () => {
  listing({
    home: [
      { id: "a", title: "Narrative" },
      { id: "b", title: "Plat" },
    ],
  });
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home"]}
      released={[
        { document_id: "a", title: "Narrative", released: true },
        { document_id: "b", title: "Plat", released: false },
      ]}
      onSaved={vi.fn()}
    />,
  );
  expect(node.textContent).toContain("Shown to viewers");
  expect(node.textContent).toContain("Not reaching viewers");
  expect(button("Save evidence documents")).toBeUndefined();
});

it("keeps a released document the person can no longer list so it can be withdrawn", async () => {
  listing({ home: [] });
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home"]}
      released={[{ document_id: "gone", title: null, released: false }]}
      onSaved={vi.fn()}
    />,
  );
  expect(node.textContent).toContain("A document you cannot read");
  expect(boxes()[0].checked).toBe(true);
});

it("filters by title and saves the complete selection", async () => {
  listing({
    home: [
      { id: "a", title: "Narrative" },
      { id: "b", title: "Plat" },
    ],
  });
  const state = {
    can_manage: true,
    publication: {
      evidence_documents: [{ document_id: "b", title: "Plat", released: true }],
    },
  };
  update.mockResolvedValue(state);
  const onSaved = vi.fn();
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home"]}
      released={[]}
      onSaved={onSaved}
    />,
  );
  const filter = node.querySelector<HTMLInputElement>(
    'input[aria-label="Filter documents"]',
  )!;
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!;
    setter.call(filter, "pla");
    filter.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(boxes()).toHaveLength(1);
  await act(async () => boxes()[0].click());
  await act(async () => button("Save evidence documents")!.click());
  expect(update).toHaveBeenCalledWith("ws", ["b"]);
  expect(onSaved).toHaveBeenCalledWith(state);
});

it("reports a failed save and keeps the selection", async () => {
  listing({ home: [{ id: "a", title: "Narrative" }] });
  update.mockRejectedValue(new Error("This document cannot be released."));
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home"]}
      released={[]}
      onSaved={vi.fn()}
    />,
  );
  await act(async () => boxes()[0].click());
  await act(async () => button("Save evidence documents")!.click());
  expect(node.querySelector('[role="alert"]')?.textContent).toContain(
    "cannot be released",
  );
  expect(boxes()[0].checked).toBe(true);
});

it("says when the documents could not be loaded", async () => {
  apiFetch.mockRejectedValue(new Error("boom"));
  await mount(
    <PublishedAppEvidenceDocuments
      workspaceId="ws"
      projectIds={["home"]}
      released={[]}
      onSaved={vi.fn()}
    />,
  );
  expect(node.querySelector('[role="alert"]')?.textContent).toContain(
    "could not be loaded",
  );
});
