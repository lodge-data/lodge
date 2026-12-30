// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/client";
import { NewItemDialog } from "./NewItemDialog";

const api = vi.hoisted(() => ({
  kinds: [] as unknown[],
  posts: [] as unknown[],
  refusal: null as unknown,
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: async (_path: string, init?: RequestInit) => {
    if (init?.method !== "POST") return { entity_types: api.kinds };
    api.posts.push(JSON.parse(String(init.body)));
    if (api.refusal) throw api.refusal;
    return { id: "new" };
  },
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const onClose = vi.fn();
const onCreated = vi.fn();
const onKinds = vi.fn();
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  vi.clearAllMocks();
  api.kinds = [
    {
      name: "person",
      display_name: "Person",
      properties: [{ name: "home_town", type: "string" }],
    },
    { name: "company", display_name: "Company", properties: [] },
  ];
  api.posts = [];
  api.refusal = null;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function show(initialKind = "person") {
  await act(async () =>
    root.render(
      <MemoryRouter>
        <NewItemDialog
          projectId="project"
          initialKind={initialKind}
          onKinds={onKinds}
          onClose={onClose}
          onCreated={onCreated}
        />
      </MemoryRouter>,
    ),
  );
}
const button = (text: string) =>
  [...document.querySelectorAll("button")].find(
    (node) => node.textContent === text,
  )!;
const nameInput = () =>
  document.querySelector<HTMLInputElement>('input[maxlength="512"]')!;
async function type(input: HTMLInputElement, value: string) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      "value",
    )!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

it("offers every kind of the model, saves, and keeps going for another", async () => {
  await show();
  expect(
    [...document.querySelectorAll("option")].map((node) => node.textContent),
  ).toEqual(["Choose a kind", "Company", "Person"]);
  expect(button("Save").disabled).toBe(true);
  await type(nameInput(), " Maya ");
  await type(
    document.querySelector<HTMLInputElement>('[aria-label="Home Town"]')!,
    "Madison",
  );
  await act(async () => button("Save and add another").click());
  expect(api.posts).toEqual([
    {
      project_id: "project",
      entity_type: "person",
      canonical_name: "Maya",
      properties: { home_town: "Madison" },
    },
  ]);
  expect(onCreated).toHaveBeenCalledOnce();
  expect(onClose).not.toHaveBeenCalled();
  expect(nameInput().value).toBe("");
  await type(nameInput(), "Sam");
  await act(async () => button("Save").click());
  expect(onClose).toHaveBeenCalledOnce();
});

it("links to the item that already has the name and keeps what was typed", async () => {
  api.refusal = new ApiRequestError({
    status: 409,
    message: "Conflict",
    rawDetail: { message: "taken", entity_ids: ["one"] },
  });
  await show();
  await type(nameInput(), "Maya");
  await act(async () => button("Save").click());
  expect(
    document.querySelector('[role="alert"] a')?.getAttribute("href"),
  ).toContain("/entities/one");
  expect(nameInput().value).toBe("Maya");
  expect(onClose).not.toHaveBeenCalled();
});

it("leads to the first kind when the project has none", async () => {
  api.kinds = [];
  await show("");
  await act(async () => button("Create a kind").click());
  expect(onKinds).toHaveBeenCalledOnce();
});
