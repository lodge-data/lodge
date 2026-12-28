// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import { ActiveBranchesPill } from "./ActiveBranchesPill";
import { BranchListItem } from "./BranchListItem";
import {
  ProjectBranchContext,
  type ProjectBranchContextValue,
} from "./ProjectBranchContext";
import type { ProjectBranch } from "./api";
import {
  ONTOLOGY_COLLAB_KINDS,
  branchesEditingResource,
  formatChangeSummary,
  formatRelativeActivity,
} from "./branchCollabSummary";

function makeBranch(overrides: Partial<ProjectBranch> = {}): ProjectBranch {
  return {
    id: "b-1",
    project_id: "proj-1",
    name: "Touchpoints",
    description: null,
    status: "active",
    created_by: "u-1",
    created_by_name: "Selma",
    proposed_at: null,
    proposed_by: null,
    merged_at: null,
    merged_by: null,
    archived_at: null,
    created_at: "2026-12-11T10:00:00Z",
    updated_at: "2026-12-11T12:00:00Z",
    last_activity_at: "2026-12-11T12:00:00Z",
    total_changes: 4,
    uncommitted_changes: 4,
    commit_count: 0,
    change_counts: {
      app_workspace: 1,
      relationship_type: 1,
      ontology_operation: 2,
    },
    active_run_action: null,
    active_agent_count: 0,
    touched_resources: [
      {
        resource_kind: "app_workspace",
        resource_id: "app-copy-1",
        logical_resource_id: "app-main-1",
        display_name: "Internal Ops",
        change_type: "updated",
      },
      {
        resource_kind: "relationship_type",
        resource_id: "rel-1",
        logical_resource_id: "rel-1",
        display_name: "touchpoint_link",
        change_type: "created",
      },
    ],
    overlapping_branch_names: [],
    ...overrides,
  };
}

let root: Root | null = null;
let container: HTMLDivElement | null = null;

afterEach(() => {
  if (root) {
    act(() => root?.unmount());
    root = null;
  }
  container?.remove();
  container = null;
});

describe("branch collaboration visibility helpers and UI", () => {
  it("formats compact relative timestamps and plain-language change summaries", () => {
    const now = Date.parse("2026-12-11T12:15:00Z");
    expect(formatRelativeActivity("2026-12-11T12:14:40Z", now)).toBe("just now");
    expect(formatRelativeActivity("2026-12-11T12:00:00Z", now)).toBe("15m ago");
    expect(formatRelativeActivity("2026-12-11T09:15:00Z", now)).toBe("3h ago");
    expect(formatRelativeActivity("2026-12-09T12:15:00Z", now)).toBe("2d ago");

    expect(
      formatChangeSummary({
        app_workspace: 1,
        relationship_type: 2,
        ontology_operation: 1,
        entity: 5,
      }),
    ).toBe("1 app · 3 ontology · 5 records");
    expect(formatChangeSummary({}, 0)).toBe("No changes");
  });

  it("detects other active branches editing the same resource on Main and across sibling forks", () => {
    const branchA = makeBranch({ id: "b-a", name: "Touchpoints" });
    const branchB = makeBranch({
      id: "b-b",
      name: "Ops Refresh",
      touched_resources: [
        {
          resource_kind: "app_workspace",
          resource_id: "app-copy-2",
          logical_resource_id: "app-main-1",
          display_name: "Internal Ops",
          change_type: "updated",
        },
      ],
    });
    const mergedBranch = makeBranch({
      id: "b-m",
      name: "Old Merged",
      status: "merged",
    });

    // From Main (activeBranchId = null), both active branches match Main's app id.
    const onMain = branchesEditingResource(
      [branchA, branchB, mergedBranch],
      null,
      { resourceKind: "app_workspace", resourceId: "app-main-1" },
    );
    expect(onMain.map((m) => m.branch.name)).toEqual([
      "Touchpoints",
      "Ops Refresh",
    ]);

    // From inside Branch A viewing its forked app-copy-1, sibling Branch B still matches.
    const onBranchA = branchesEditingResource(
      [branchA, branchB, mergedBranch],
      "b-a",
      { resourceKind: "app_workspace", resourceId: "app-copy-1" },
    );
    expect(onBranchA.map((m) => m.branch.name)).toEqual(["Ops Refresh"]);

    // Ontology Studio matches any active branch touching ontology kinds.
    const ontologyMatches = branchesEditingResource([branchA, branchB], null, {
      resourceKinds: ONTOLOGY_COLLAB_KINDS,
    });
    expect(ontologyMatches.map((m) => m.branch.name)).toEqual(["Touchpoints"]);
  });

  it("renders PR-style author, scope summary, live agent state, and sibling overlap in BranchListItem", () => {
    const onSelect = vi.fn();
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    const branch = makeBranch({
      active_agent_count: 1,
      overlapping_branch_names: ["Ops Refresh"],
    });

    act(() => {
      root?.render(
        <BranchListItem
          branch={branch}
          current={false}
          selected={true}
          onSelect={onSelect}
        />,
      );
    });

    expect(container.textContent).toContain("Touchpoints");
    expect(container.textContent).toContain("Selma");
    expect(container.textContent).toContain("1 app · 3 ontology");
    expect(container.textContent).toContain("Agent active");
    expect(container.textContent).toContain("Overlaps Ops Refresh");

    const button = container.querySelector("button");
    act(() => button?.click());
    expect(onSelect).toHaveBeenCalledTimes(1);
  });

  it("renders ActiveBranchesPill when another branch touches the resource and hides when none do", () => {
    const branch = makeBranch();
    const ctx: ProjectBranchContextValue = {
      projectId: "proj-1",
      canManage: true,
      environments: [branch],
      activeEnvironment: null,
      isBranch: false,
      loading: false,
      enterBranch: vi.fn(),
      exitBranch: vi.fn(),
      createBranch: vi.fn(),
      viewBranch: vi.fn(),
      refreshEnvironments: vi.fn(),
    };

    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);

    act(() => {
      root?.render(
        <MemoryRouter>
          <TooltipProvider>
            <ProjectBranchContext.Provider value={ctx}>
              <ActiveBranchesPill
                resourceKind="app_workspace"
                resourceId="app-main-1"
              />
            </ProjectBranchContext.Provider>
          </TooltipProvider>
        </MemoryRouter>,
      );
    });

    const trigger = container.querySelector<HTMLButtonElement>(
      'button[aria-label="1 branch editing"]',
    );
    expect(trigger).not.toBeNull();
    expect(trigger?.textContent).toContain("1 branch editing");

    // Switching to an untouched resource hides the pill completely.
    act(() => {
      root?.render(
        <MemoryRouter>
          <TooltipProvider>
            <ProjectBranchContext.Provider value={ctx}>
              <ActiveBranchesPill
                resourceKind="app_workspace"
                resourceId="unrelated-app"
              />
            </ProjectBranchContext.Provider>
          </TooltipProvider>
        </MemoryRouter>,
      );
    });
    expect(container.querySelector("button")).toBeNull();
  });
});
