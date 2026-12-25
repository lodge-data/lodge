// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type { AssetTagView } from "./api";
import {
  AssetAnnotationEditor,
  AssetAnnotationSummary,
} from "./AssetAnnotations";

const notices = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: notices }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let host: HTMLDivElement;
let root: Root;
let requests: Array<{ method: string; path: string; body: unknown }>;
let failDelete: boolean;

const NAME = "Acme roster - client rows";
const NOTE = "Raw roster tab.\nFeeds Acme shared sheets - entities.";
const TAGS: AssetTagView[] = [{ label: "feeds transform", color: "#2563eb" }];

function summary(
  tags: AssetTagView[] = TAGS,
  note: string | null = NOTE,
  maxTags?: number,
) {
  return (
    <AssetAnnotationSummary
      name={NAME}
      tags={tags}
      note={note}
      maxTags={maxTags}
    />
  );
}

function editor(onChanged: (patch: unknown) => void) {
  return (
    <AssetAnnotationEditor
      projectId="project"
      kind="datatable"
      assetId="table-1"
      tags={TAGS}
      onChanged={onChanged}
    />
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  requests = [];
  failDelete = false;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  setApiFetchTransport(async (path, init) => {
    const method = init?.method ?? "GET";
    requests.push({
      method,
      path,
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    if (path.includes("/notes")) return new Response(null, { status: 404 });
    if (path.endsWith("/tags/labels?include_colors=true")) {
      return Response.json([{ label: "ontology", color: "#16a34a" }]);
    }
    if (method === "DELETE" && failDelete) {
      return Response.json({ detail: "Delete refused" }, { status: 500 });
    }
    if (method === "DELETE") return new Response(null, { status: 204 });
    const { label, color } = JSON.parse(String(init?.body));
    return Response.json(
      { id: "tag", label, color: color ?? "#16a34a" },
      { status: 201 },
    );
  });
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});

it("shows every tag and reveals the full note from its icon", async () => {
  await act(async () =>
    root.render(
      summary([
        { label: "client data", color: null },
        { label: "feeds transform", color: "#2563eb" },
        { label: "ontology", color: "#16a34a" },
        { label: "pipeline", color: null },
      ]),
    ),
  );
  expect(
    [...host.querySelectorAll('[data-testid="tag-chip"]')].map((chip) =>
      chip.getAttribute("data-label"),
    ),
  ).toEqual(["client data", "feeds transform", "ontology", "pipeline"]);
  const trigger = host.querySelector<HTMLButtonElement>(
    '[data-testid="asset-note-hover"]',
  );
  expect(trigger).not.toBeNull();
  await act(async () => trigger?.click());
  expect(document.body.textContent).toContain(
    "Feeds Acme shared sheets - entities.",
  );
});

it("keeps the note closed when its icon only receives focus", async () => {
  vi.useFakeTimers();
  try {
    await act(async () => root.render(summary()));
    const trigger = host.querySelector<HTMLButtonElement>(
      '[data-testid="asset-note-hover"]',
    );
    // A dialog autofocusing its first button must not pop the note open.
    await act(async () => {
      trigger?.focus();
      vi.advanceTimersByTime(1000);
    });
    expect(document.body.textContent).not.toContain(
      "Feeds Acme shared sheets - entities.",
    );
    expect(trigger?.getAttribute("aria-expanded")).toBe("false");
  } finally {
    vi.useRealTimers();
  }
});

it("renders nothing for an asset with no tags and no note", async () => {
  await act(async () => root.render(summary([], null)));
  expect(host.innerHTML).toBe("");
});

it.each([
  { label: "ontology", color: undefined },
  { label: "custom", color: "#cb3541" },
])(
  "adds $label with its chosen or inherited color",
  async ({ label, color }) => {
    const changed = vi.fn();
    await act(async () => root.render(editor(changed)));
    await act(async () =>
      host
        .querySelector<HTMLButtonElement>('[data-testid="tag-editor-open"]')
        ?.click(),
    );
    const input = host.querySelector<HTMLInputElement>(
      '[data-testid="tag-editor-input"]',
    );
    await act(async () => {
      const setValue = Object.getOwnPropertyDescriptor(
        HTMLInputElement.prototype,
        "value",
      )?.set;
      if (color) {
        const picker = host.querySelector<HTMLInputElement>(
          'input[type="color"]',
        )!;
        setValue?.call(picker, color);
        picker.dispatchEvent(new Event("input", { bubbles: true }));
      }
      setValue?.call(input, label);
      input?.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () =>
      input?.dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
      ),
    );
    const create = requests.find(
      (request) => request.method === "POST" && request.path.endsWith("/tags"),
    );
    expect(create?.body).toEqual({
      asset_kind: "datatable",
      asset_id: "table-1",
      label,
      ...(color && { color }),
    });
    expect(changed).toHaveBeenCalledExactlyOnceWith({
      tags: [...TAGS, { label, color: color ?? "#16a34a" }].sort((a, b) =>
        a.label.localeCompare(b.label),
      ),
    });
  },
);

it("removes a tag by patching the row once the server confirms", async () => {
  const changed = vi.fn();
  await act(async () => root.render(editor(changed)));
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>(
        '[data-testid="tag-chip-remove-feeds transform"]',
      )
      ?.click(),
  );
  expect(changed).toHaveBeenCalledExactlyOnceWith({ tags: [] });
});

it("keeps the tag and reports the error when removing it fails", async () => {
  failDelete = true;
  const changed = vi.fn();
  await act(async () => root.render(editor(changed)));
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>(
        '[data-testid="tag-chip-remove-feeds transform"]',
      )
      ?.click(),
  );
  expect(host.querySelector('[data-label="feeds transform"]')).not.toBeNull();
  expect(notices.error).toHaveBeenCalledTimes(1);
  expect(changed).not.toHaveBeenCalled();
});

it("caps tags to fit a row and lists the rest with the note", async () => {
  const tags = ["a", "b", "c", "d", "e"].map((label) => ({
    label,
    color: null,
  }));
  await act(async () => root.render(summary(tags, NOTE, 3)));
  expect(
    [...host.querySelectorAll('[data-testid="tag-chip"]')].map((chip) =>
      chip.getAttribute("data-label"),
    ),
  ).toEqual(["a", "b", "c"]);
  const trigger = host.querySelector<HTMLButtonElement>(
    '[data-testid="asset-note-hover"]',
  );
  expect(trigger?.textContent).toContain("+2");
  await act(async () => trigger?.click());
  const card = document.querySelector('[data-slot="hover-card-content"]');
  expect(
    [...(card?.querySelectorAll('[data-testid="tag-chip"]') ?? [])].map(
      (chip) => chip.getAttribute("data-label"),
    ),
  ).toEqual(["d", "e"]);
  expect(card?.textContent).toContain("Feeds Acme shared sheets - entities.");
});

it("collapses tags to colored dots and names them all in the card", async () => {
  const tags = ["a", "b", "c", "d", "e", "f", "g"].map((label, index) => ({
    label,
    color:
      index === 0 ? "#16a34a" : index === 1 ? "red;background:url(x)" : null,
  }));
  await act(async () => root.render(summary(tags, null, 0)));
  expect(host.querySelector('[data-testid="tag-chip"]')).toBeNull();
  const dots = [
    ...host.querySelectorAll<HTMLElement>('[data-testid="tag-dot"]'),
  ];
  expect(dots.map((dot) => dot.getAttribute("data-label"))).toEqual([
    "a",
    "b",
    "c",
    "d",
    "e",
  ]);
  expect(dots[0].style.backgroundColor).toBe("rgb(22, 163, 74)");
  // A color that is not hex never reaches the style attribute.
  expect(dots[1].getAttribute("style")).toBeNull();
  const trigger = host.querySelector<HTMLButtonElement>(
    '[data-testid="asset-note-hover"]',
  );
  expect(trigger?.textContent).toContain("+2");
  await act(async () => trigger?.click());
  const card = document.querySelector('[data-slot="hover-card-content"]');
  expect(
    [...(card?.querySelectorAll('[data-testid="tag-chip"]') ?? [])].map(
      (chip) => chip.getAttribute("data-label"),
    ),
  ).toEqual(["a", "b", "c", "d", "e", "f", "g"]);
});
