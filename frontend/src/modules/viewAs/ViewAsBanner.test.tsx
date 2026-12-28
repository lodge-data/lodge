// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { getViewAs, setViewAs } from "@/api/viewAs";
import {
  ProjectBranchContext,
  type ProjectBranchContextValue,
} from "@/modules/branches/ProjectBranchContext";
import { ViewAsBanner } from "./ViewAsBanner";

const api = vi.hoisted(() => ({
  endViewAs: vi.fn(),
  listPersonas: vi.fn(),
  startReady: vi.fn(),
  enterSession: vi.fn(),
}));
vi.mock("./api", () => api);

let container: HTMLDivElement;
const assign = vi.fn();

beforeEach(() => {
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.appendChild(container);
  api.listPersonas.mockResolvedValue({
    personas: [
      { id: "coach", name: "New coach", problem: null },
      { id: "gone", name: "Old parent", problem: "That app is not published." },
    ],
    max: 50,
  });
  api.endViewAs.mockResolvedValue(undefined);
  vi.stubGlobal("location", { ...window.location, assign });
});

afterEach(() => {
  container.remove();
  setViewAs(null);
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

async function render() {
  const root = createRoot(container);
  await act(async () => {
    root.render(<ViewAsBanner />);
  });
  return root;
}

describe("ViewAsBanner", () => {
  it("shows nothing outside a view-as session", async () => {
    await render();
    expect(container.textContent).toBe("");
  });

  it("names who is viewed and offers only usable personas to switch to", async () => {
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 0,
    });
    await render();

    expect(container.textContent).toContain(
      "Viewing as Theo Harlan, read only",
    );
    const options = [...container.querySelectorAll("option")].map(
      (option) => option.textContent,
    );
    expect(options).toEqual(["Switch to", "New coach"]);
    expect(container.textContent).not.toContain("not cleared");
  });

  it("says how many marked records the administrator is not cleared to see", async () => {
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 3,
    });
    await render();

    expect(container.textContent).toContain(
      "3 marked records are left out because you are not cleared for them.",
    );
  });

  it("says so in the singular for one marked record", async () => {
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 1,
    });
    await render();

    expect(container.textContent).toContain(
      "1 marked record is left out because you are not cleared for it.",
    );
  });

  it("ends the session and returns to the administrator's own view", async () => {
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 0,
    });
    await render();

    const end = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "End",
    );
    await act(async () => {
      end?.click();
    });

    expect(api.endViewAs).toHaveBeenCalledWith(
      expect.objectContaining({ projectId: "p1", sessionId: "s1" }),
    );
    expect(getViewAs()).toBeNull();
    expect(assign).toHaveBeenCalledWith("/projects/p1");
  });

  it("offers Main and the branches the viewed person may read", async () => {
    setViewAs({
      token: "t",
      sessionId: "s1",
      projectId: "p1",
      tenantId: null,
      label: "Theo Harlan",
      withheld: 0,
    });
    const viewBranch = vi.fn();
    const branches = {
      projectId: "p1",
      environments: [{ id: "b1", name: "New intake" }],
      activeEnvironment: { id: "b1", name: "New intake" },
      loading: false,
      viewBranch,
    } as unknown as ProjectBranchContextValue;
    const root = createRoot(container);
    await act(async () => {
      root.render(
        <ProjectBranchContext.Provider value={branches}>
          <ViewAsBanner />
        </ProjectBranchContext.Provider>,
      );
    });
    const picker = container.querySelector<HTMLSelectElement>(
      'select[aria-label="Branch to view"]',
    )!;
    expect([...picker.options].map((option) => option.textContent)).toEqual([
      "Main",
      "New intake",
    ]);
    expect(picker.value).toBe("b1");
    await act(async () => {
      picker.value = "";
      picker.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(viewBranch).toHaveBeenCalledWith(null);
  });
});
