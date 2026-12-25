// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock("../api", async (original) => ({
  ...(await original<object>()),
  accessRequest: request,
}));
vi.mock("../jobState", () => ({
  useAccessJob: () => ({ job: null, error: null }),
  running: () => false,
}));
vi.mock("@/providers/AuthProvider", () => ({
  useAuth: () => ({ user: { user_id: "actor" } }),
}));
vi.mock("@/components/shared/AssetPickerInput", () => ({
  AssetPickerInput: () => null,
}));

import { SealedReview } from "../SealedReview";
import { MarkingAssignments } from "./Assignments";
import type { Marking } from "./api";

const context = { projectId: "project", tenantId: "tenant" };
const marking: Marking = {
  id: "key",
  dimension_id: "dimension",
  name: "Retained classification",
  value: "CONFIDENTIAL",
  sealed: true,
  project_id: "project",
  project_name: "Project",
  default_operations: [],
  caller: { may_assign: false, may_remove: true, may_grant: false },
};

describe("retained marking decisions", () => {
  let container: HTMLDivElement;
  let root: Root;
  beforeEach(() => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    request.mockReset();
    container = document.createElement("div");
    document.body.append(container);
    root = createRoot(container);
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    container.remove();
  });

  it("keeps an inert sealed assignment and reports review rather than claiming removal", async () => {
    request.mockImplementation((_context, _path, method) =>
      Promise.resolve(
        method === "DELETE"
          ? { removed: false, sealed_floor_ids: ["floor"] }
          : {
              items: [
                {
                  id: "assignment",
                  target_kind: "entity",
                  target_id: "record",
                  operations: [],
                  property_name: null,
                  sealed: true,
                  origin: "manual",
                  assigned_by: null,
                },
              ],
              total: 1,
            },
      ),
    );
    await act(async () =>
      root.render(<MarkingAssignments context={context} marking={marking} />),
    );
    expect(container.textContent).toContain("No content restrictions");
    expect(container.textContent).toContain("No original person recorded");
    const remove = [...container.querySelectorAll("button")].find(
      (button) => button.textContent === "Remove",
    );
    expect(remove).toBeDefined();
    await act(async () => remove!.click());
    expect(container.textContent).toContain(
      "Assignment retained. Two authorized people must review its removal.",
    );
    expect(container.textContent).not.toContain("Assignment removed.");
    expect(container.textContent).toContain("Restricted record");
  });

  it("shows current source support separately from the retained original decision", async () => {
    request.mockResolvedValue({
      items: [
        {
          id: "copy",
          target_kind: "entity",
          target_id: "record",
          operations: ["agent"],
          original_operations: ["agent", "export"],
          source_owned: true,
          property_name: null,
          sealed: true,
          origin: "manual",
          assigned_by: null,
        },
      ],
      total: 1,
    });
    await act(async () =>
      root.render(<MarkingAssignments context={context} marking={marking} />),
    );
    expect(container.textContent).toContain("Follows original source");
    const details = container.querySelector("details")!;
    expect(details.open).toBe(false);
    expect(details.textContent).toContain("Original restrictions");
    expect(details.textContent).toContain("Export");
    const current = details.parentElement!.querySelector("p")!;
    expect(current.textContent).not.toContain("Export");
    expect(current.textContent).toContain("AI access");
  });

  it("identifies control-only review without labeling it as a content viewing restriction", async () => {
    request.mockResolvedValue({
      items: [
        {
          id: "floor",
          operation: "read",
          control_only: true,
          property_name: null,
          key_id: marking.id,
          version: 1,
          evidence_digest: "digest",
          approvals: [],
          work_id: null,
        },
      ],
      next_cursor: null,
    });
    await act(async () =>
      root.render(<SealedReview context={context} editable keys={[marking]} />),
    );
    await act(async () => {
      const details = container.querySelector("details")!;
      details.open = true;
      details.dispatchEvent(new Event("toggle"));
    });
    expect(container.textContent).toContain("Removal approval");
    expect(container.textContent).not.toContain("View progress");
    expect(container.textContent).toContain("0 of 2 approvals");
  });
});
