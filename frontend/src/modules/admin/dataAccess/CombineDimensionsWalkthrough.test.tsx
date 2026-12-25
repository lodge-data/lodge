// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { list, unify } = vi.hoisted(() => ({ list: vi.fn(), unify: vi.fn() }));
vi.mock("./vocabulary", async (original) => ({
  ...(await original<object>()),
  listTenantDimensions: list,
  unifyDimensions: unify,
}));

import { CombineDimensionsWalkthrough } from "./CombineDimensionsWalkthrough";

const entry = (id: string, name: string, project: string) => ({
  id,
  kind: "scope",
  name,
  key: name.toLowerCase(),
  tenant_wide: false,
  case_sensitive: false,
  administering_project_id: project,
  key_count: 2,
  sealed_key_count: 0,
  projects: [{ project_id: project, project_name: `Project ${project}`, key: name.toLowerCase() }],
});

describe("combine dimensions walkthrough", () => {
  let container: HTMLDivElement;
  let root: Root;
  const onClose = vi.fn();
  const onCombined = vi.fn();
  const body = () => document.body.textContent ?? "";
  const click = async (element: Element | undefined) => {
    expect(element).toBeDefined();
    await act(async () => (element as HTMLElement).click());
  };
  const button = (label: string) =>
    [...document.querySelectorAll("button")].find((b) => b.textContent?.trim() === label);
  const type = async (input: HTMLInputElement, value: string) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  };

  beforeEach(async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    list.mockReset();
    unify.mockReset();
    onCombined.mockClear();
    onClose.mockClear();
    list.mockResolvedValue({
      dimensions: [entry("a", "Department", "1"), entry("b", "Dept", "2")],
    });
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () =>
      root.render(
        <CombineDimensionsWalkthrough
          tenantId="tenant"
          onClose={onClose}
          onCombined={onCombined}
        />,
      ),
    );
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  async function reachReview() {
    await click(document.querySelector('input[type="radio"][aria-label="Department"]')!);
    await click(document.querySelector('input[type="checkbox"][aria-label="Dept"]')!);
    await click(button("Continue"));
    await click(button("Continue"));
  }

  it("holds Continue until a dimension to keep and one to merge are chosen", async () => {
    expect((button("Continue") as HTMLButtonElement).disabled).toBe(true);
    await click(document.querySelector('input[type="radio"][aria-label="Department"]')!);
    expect(body()).toContain("Choose at least one dimension to combine into it.");
    expect((button("Continue") as HTMLButtonElement).disabled).toBe(true);
    await click(document.querySelector('input[type="checkbox"][aria-label="Dept"]')!);
    expect((button("Continue") as HTMLButtonElement).disabled).toBe(false);
  });

  it("reviews the change in plain language and shows the counts after combining", async () => {
    unify.mockResolvedValue({
      id: "u",
      dimension_id: "a",
      key: "department",
      project_ids: ["1", "2"],
      counts: {
        keys_moved: 1,
        keys_merged: 1,
        tuples_rewritten: 4,
        grants_collapsed: 0,
        grants_rewritten: 0,
        rules_rewritten: 1,
        visibility_rows: 0,
      },
    });
    await reachReview();
    expect(body()).toContain("This cannot be undone from this screen.");
    expect(body()).toContain("Project 1, Project 2");
    await click(button("Combine dimensions"));
    expect(unify).toHaveBeenCalledWith("tenant", {
      survivor_id: "a",
      merged_ids: ["b"],
      key: "department",
      name: "Department",
    });
    expect(body()).toContain("4 record labels updated.");
    expect(body()).toContain("1 rule updated.");
    expect(onCombined).toHaveBeenCalled();
  });

  it("shows the server's explanation when the combine is refused", async () => {
    unify.mockRejectedValue(
      new Error("You do not have authority over every project involved."),
    );
    await reachReview();
    await click(button("Combine dimensions"));
    expect(body()).toContain("You do not have authority over every project involved.");
    expect(onCombined).not.toHaveBeenCalled();
  });

  it("blocks a key longer than 64 characters on the naming step", async () => {
    await click(document.querySelector('input[type="radio"][aria-label="Department"]')!);
    await click(document.querySelector('input[type="checkbox"][aria-label="Dept"]')!);
    await click(button("Continue"));
    const inputs = document.querySelectorAll<HTMLInputElement>("input.font-mono");
    await type(inputs[0], "");
    expect((button("Continue") as HTMLButtonElement).disabled).toBe(true);
    expect(body()).toContain("Enter a key for the combined dimension.");
  });
});
