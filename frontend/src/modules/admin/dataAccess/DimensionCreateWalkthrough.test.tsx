// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("./api", async (original) => ({
  ...(await original<object>()),
  accessRequest: request,
}));

import { DimensionCreateWalkthrough } from "./DimensionCreateWalkthrough";
import { createNameProblem } from "./vocabulary";

describe("dimension name check", () => {
  it("needs both a name and a key within the limits", () => {
    expect(createNameProblem("", "k")).not.toBeNull();
    expect(createNameProblem("Name", "k".repeat(65))).not.toBeNull();
    expect(createNameProblem("Name", "key")).toBeNull();
  });
});

describe("dimension create walkthrough", () => {
  let container: HTMLDivElement;
  let root: Root;
  const onCreated = vi.fn();
  const onClose = vi.fn();
  const button = (label: string) =>
    [...document.querySelectorAll("button")].find((b) =>
      b.textContent?.includes(label),
    );
  const click = async (element: Element | undefined) => {
    expect(element).toBeDefined();
    await act(async () => (element as HTMLElement).click());
  };
  const type = async (input: HTMLInputElement, value: string) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
  };

  beforeEach(async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    request.mockReset();
    onCreated.mockClear();
    onClose.mockClear();
    request.mockResolvedValue({ id: "new" });
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
    await act(async () =>
      root.render(
        <DimensionCreateWalkthrough
          context={{ projectId: "p", tenantId: "t" }}
          onClose={onClose}
          onCreated={onCreated}
        />,
      ),
    );
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  async function fill() {
    const inputs = document.querySelectorAll<HTMLInputElement>("input");
    await type(inputs[0], "Department");
    await type(inputs[1], "department");
    await click(button("Continue"));
    await click(button("Continue"));
  }

  it("keeps the dimension private to the project by default", async () => {
    await fill();
    expect(button("Only this project")?.getAttribute("aria-pressed")).toBe("true");
    await click(button("Continue"));
    await click(button("Create dimension"));
    expect(request).toHaveBeenCalledWith(
      { projectId: "p", tenantId: "t" },
      "/dimensions",
      "POST",
      { name: "Department", key: "department", kind: "scope", tenant_wide: false },
    );
    expect(onCreated).toHaveBeenCalled();
  });

  it("sends tenant_wide when the whole organization is chosen", async () => {
    await fill();
    await click(button("Whole organization"));
    await click(button("Continue"));
    await click(button("Create dimension"));
    expect(request.mock.calls[0][3]).toMatchObject({ tenant_wide: true });
  });
});
