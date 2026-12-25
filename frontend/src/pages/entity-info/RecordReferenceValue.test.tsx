// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiRequestError } from "@/api/client";
import { recordIdOf } from "./recordReference";
import { RecordReferenceValue } from "./RecordReferenceValue";

const state = vi.hoisted(() => ({
  paths: [] as string[],
  answer: null as unknown,
}));
vi.mock("@/api/client", async (original) => ({
  ...(await original<typeof import("@/api/client")>()),
  apiFetch: async (path: string) => {
    state.paths.push(path);
    if (state.answer instanceof Error) throw state.answer;
    return state.answer;
  },
}));

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const TEAM = "a0000140-0000-4000-9000-000000000140";
const OTHER_PROJECT = "aaaaaaaa-0000-4000-8000-000000000003";
let host: HTMLDivElement;
let root: Root;

beforeEach(() => {
  state.paths = [];
  state.answer = null;
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

async function render(id: string) {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <RecordReferenceValue id={id} />
      </MemoryRouter>,
    );
  });
}

describe("recordIdOf", () => {
  it("reads a single UUID string as a record id", () => {
    expect(recordIdOf(` ${TEAM.toUpperCase()} `)).toBe(TEAM);
  });

  it("leaves other values alone", () => {
    expect(recordIdOf("Oregon")).toBeNull();
    expect(recordIdOf([TEAM])).toBeNull();
    expect(recordIdOf(42)).toBeNull();
  });
});

describe("RecordReferenceValue", () => {
  it("links to the record in the project that owns it", async () => {
    state.answer = {
      id: TEAM,
      canonical_name: "University of Oregon men basketball",
      project_id: OTHER_PROJECT,
    };

    await render(TEAM);

    const link = host.querySelector<HTMLAnchorElement>("[data-testid='record-reference-link']");
    expect(link?.textContent).toBe("University of Oregon men basketball");
    expect(link?.getAttribute("href")).toBe(`/projects/${OTHER_PROJECT}/entities/${TEAM}`);
    expect(host.textContent).toContain(TEAM);
    expect(state.paths[0]).toContain(`/ontology/entities/${TEAM}?`);
  });

  it("keeps the id visible when it names no readable record", async () => {
    state.answer = new ApiRequestError({ message: "Entity not found", status: 404 });

    await render(TEAM);

    expect(host.querySelector("[data-testid='record-reference-link']")).toBeNull();
    expect(host.textContent).toBe(TEAM);
  });
});
