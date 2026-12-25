import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { ProjectBranchChanges } from "./ProjectBranchChanges";
import { ChangeInspector, RunProgress } from "./BranchReviewDetails";
import { useBranchReview } from "./useBranchReview";
import { useProjectBranch } from "./ProjectBranchContext";
import type {
  MergeVerification,
  ProjectBranch,
  ProjectBranchChange,
  ProjectBranchRun,
} from "./api";

vi.mock("./useBranchReview", () => ({ useBranchReview: vi.fn() }));
vi.mock("./ProjectBranchContext", () => ({ useProjectBranch: vi.fn() }));

const branch = {
  id: "branch",
  status: "active",
  name: "Working branch",
} as ProjectBranch;
function state() {
  return {
    review: {
      ready: false,
      commit_id: "commit",
      has_staged: true,
      has_uncommitted: true,
      checks_deferred: true,
      committed_count: null,
      staged_count: null,
      untracked_count: null,
      modified_count: null,
      changes: [],
      total_changes: null,
      total_is_lower_bound: false,
      changes_truncated: true,
      latest_commit: null,
      latest_run: null,
      checks: [],
      has_more: true,
      offset: 0,
    },
    run: undefined,
    error: undefined,
    pollError: undefined,
    busy: false,
    loading: false,
    refresh: vi.fn(),
    mutate: vi.fn(),
    start: vi.fn(),
    recoverLeftovers: vi.fn(),
    cancel: vi.fn(),
    retryPoll: vi.fn(),
  };
}
function mergeRun(verification: Partial<MergeVerification>): ProjectBranchRun {
  return {
    id: "merge",
    action: "merge",
    status: "succeeded",
    stage: "completed",
    health: null,
    progress: {},
    report: {},
    error: null,
    verification: {
      status: "verified",
      checked_at: null,
      complete: true,
      sampled_entities: 200,
      compared_entities: 200,
      difference_count: 0,
      differences: [],
      reference_problems: [],
      residual_rows: 0,
      error: null,
      ...verification,
    },
  } as unknown as ProjectBranchRun;
}
function render(environment = branch) {
  return renderToStaticMarkup(
    <TooltipProvider>
      <ConfirmProvider>
        <ProjectBranchChanges
          environment={environment}
          onEnvironmentChanged={vi.fn()}
        />
      </ConfirmProvider>
    </TooltipProvider>,
  );
}
beforeEach(() => {
  vi.mocked(useBranchReview).mockReturnValue(state());
  vi.mocked(useProjectBranch).mockReturnValue({ canManage: true } as ReturnType<
    typeof useProjectBranch
  >);
});

describe("branch review controls", () => {
  it("allows worker-validated actions when optional status probes time out", () => {
    const next = state();
    vi.mocked(useBranchReview).mockReturnValue({
      ...next,
      review: { ...next.review, has_staged: null, has_uncommitted: null },
    });
    const html = render();
    expect(html).toContain("Change status is not yet available.");
    for (const label of ["Add all", "Unstage all", "Check &amp; merge"]) {
      expect(
        html
          .split("<button")
          .find((part) => part.includes(`${label}</button>`)),
      ).not.toContain('disabled=""');
    }
    // A commit still requires a message even when availability is unknown.
    expect(
      html.split("<button").find((part) => part.includes(">Commit</button>")),
    ).toContain('disabled=""');
  });
  it("enables Check & merge with a commit while checks and counts are deferred", () => {
    const html = render();
    const button = html
      .split("<button")
      .find((part) => part.includes("Check &amp; merge</button>"));
    expect(button).toBeDefined();
    expect(button).not.toContain('disabled=""');
    expect(html).toContain("Add all");
    expect(html).toContain("Unstage all");
    expect(html).not.toContain("0 staged");
    expect(html).toContain('aria-label="Search changes"');
    expect(html).toContain('aria-label="Change status"');
  });
  it("disables merge without a commit", () => {
    const next = state();
    next.review.commit_id = null as unknown as string;
    vi.mocked(useBranchReview).mockReturnValue(next);
    expect(
      render()
        .split("<button")
        .find((part) => part.includes("Check &amp; merge</button>")),
    ).toContain('disabled=""');
  });
  it("keeps merged branches read-only", () => {
    const html = render({ ...branch, status: "merged" });
    expect(html).toContain("History");
    expect(html).not.toContain("Add all");
    expect(html).not.toContain("Check &amp; merge</button>");
    expect(html).not.toContain('aria-label="Commit message"');
    expect(html).toContain("Delete</button>");
  });
  it("gates mutation controls on branch.write", () => {
    vi.mocked(useProjectBranch).mockReturnValue({
      canManage: false,
    } as ReturnType<typeof useProjectBranch>);
    expect(render()).not.toContain("Add all");
    expect(render()).not.toContain('aria-label="Commit message"');
  });
  it("renders initial failure with retry rather than an endless loader", () => {
    vi.mocked(useBranchReview).mockReturnValue({
      ...state(),
      review: undefined,
      error: "Inspection timed out",
    });
    const html = render();
    expect(html).toContain('role="alert"');
    expect(html).toContain("Inspection timed out");
    expect(html).toContain("Retry</button>");
    expect(html).not.toContain("Loading changes");
  });
  it("summarizes nested worker check failures until opened", () => {
    vi.mocked(useBranchReview).mockReturnValue({
      ...state(),
      run: {
        id: "run",
        status: "failed",
        stage: "checks",
        health: null,
        progress: {},
        report: {
          checks: {
            checks: [
              {
                name: "Access",
                status: "failed",
                detail: "A source document is no longer accessible.",
              },
            ],
          },
        },
        error: "Merge checks failed",
      } as unknown as ProjectBranchRun,
    });
    const html = render();
    expect(html).toContain("Check failed");
    expect(html).not.toContain("A source document is no longer accessible.");
    expect(html).not.toContain("Merge checks failed");
  });
  it("shows a verified merge as a one-line banner", () => {
    vi.mocked(useBranchReview).mockReturnValue({
      ...state(),
      run: mergeRun({ status: "verified", compared_entities: 187 }),
    });
    const html = render({ ...branch, status: "merged" });
    expect(html).toContain("Merge verified");
    expect(html).toContain("187 checked items");
    expect(html).not.toContain("Merge differences found");
  });
  it("shows merge differences with every line behind a disclosure", () => {
    vi.mocked(useBranchReview).mockReturnValue({
      ...state(),
      run: mergeRun({
        status: "differences",
        difference_count: 1,
        differences: [
          "entity 'Dee Moss' (id)/relationships/total: branch=1 main=0",
        ],
        reference_problems: [
          "tabular_relationship_bundles.target_entity_ids -> entities: 1 ids",
        ],
        residual_rows: 3,
      }),
    });
    const html = render({ ...branch, status: "merged" });
    expect(html).toContain("Merge differences found");
    expect(html).toContain("(2 differences)");
    expect(html).toContain("Dee Moss");
    expect(html).toContain("tabular_relationship_bundles.target_entity_ids");
    expect(html).toContain("3 changes that were not merged");
    expect(html).not.toMatch(/<details[^>]* open/);
  });
  it("says when a merge could not be verified", () => {
    vi.mocked(useBranchReview).mockReturnValue({
      ...state(),
      run: mergeRun({
        status: "error",
        error: "branch capture failed: timeout",
      }),
    });
    const html = render({ ...branch, status: "merged" });
    expect(html).toContain("Merge not verified");
    expect(html).toContain("branch capture failed: timeout");
  });
});

describe("inspection evidence", () => {
  it("leads with complete facts and keeps fingerprints in collapsed details", () => {
    const change = {
      display_name: "Customer profile",
      change_type: "modified",
      summary: "Region changed",
      details: { before: { region: "North" }, after: { region: "South" } },
      before_fingerprint: "0123456789abcdef0123456789abcdef",
      after_fingerprint: "fedcba9876543210fedcba9876543210",
    } as unknown as ProjectBranchChange;
    const html = renderToStaticMarkup(
      <TooltipProvider>
        <ChangeInspector change={change} onClose={vi.fn()} />
      </TooltipProvider>,
    );
    expect(html).toContain("Region: North");
    expect(html).toContain("Region: South");
    expect(html.indexOf("Region changed")).toBeLessThan(
      html.indexOf("Technical versions"),
    );
    expect(html).toContain(change.before_fingerprint);
    expect(html).not.toMatch(/<details[^>]* open/);
  });
  it("shows completed work when the total is unknown", () => {
    const run = {
      status: "running",
      stage: "stage",
      progress: { completed: 2400, total: 0 },
      health: null,
    } as unknown as ProjectBranchRun;
    const html = renderToStaticMarkup(<RunProgress run={run} />);
    expect(html).toContain("2400 processed");
    expect(html).not.toContain("Cancel branch operation");
  });
});

describe("identity resolution merges", () => {
  const entity = {
    branch_id: "branch",
    resource_kind: "entity",
    change_type: "created",
    state: "untracked",
    staged: false,
    summary: null,
    before_fingerprint: null,
    after_fingerprint: "a",
    committed_fingerprint: null,
    details: {},
    created_at: "2026-11-29T00:00:00Z",
    updated_at: "2026-11-29T00:00:00Z",
  } as const;
  const survivor: ProjectBranchChange = {
    ...entity,
    id: "survivor-change",
    resource_id: "survivor",
    logical_resource_id: "survivor",
    display_name: "Lakeshore Tech Bulldogs",
    merge: { merged_into: null, merged_into_hidden: false, absorbed_count: 3 },
  };
  const member: ProjectBranchChange = {
    ...entity,
    id: "member-change",
    resource_id: "member",
    logical_resource_id: "member",
    display_name: "LA Tech",
    merge: {
      merged_into: {
        entity_id: "survivor",
        display_name: "Lakeshore Tech Bulldogs",
        change_id: "survivor-change",
      },
      merged_into_hidden: false,
      absorbed_count: 0,
    },
  };
  const hidden: ProjectBranchChange = {
    ...entity,
    id: "hidden-change",
    resource_id: "hidden",
    logical_resource_id: "hidden",
    display_name: "Coach ledger",
    merge: { merged_into: null, merged_into_hidden: true, absorbed_count: 0 },
  };
  function withChanges(changes: ProjectBranchChange[], merged: number | null) {
    const next = state();
    vi.mocked(useBranchReview).mockReturnValue({
      ...next,
      review: { ...next.review, changes, merged_changes: merged },
    });
  }

  it("marks merged-away rows and survivors and states the branch's merge count", () => {
    withChanges([survivor, member, hidden], 372);
    const html = render();
    expect(html).toContain("Merged into Lakeshore Tech Bulldogs");
    expect(html).toContain("Absorbed 3 records");
    expect(html).toContain("Merged into a record you cannot open");
    expect(html).toMatch(
      /<button[^>]*aria-pressed="false"[^>]*>372 records merged<\/button>/,
    );
  });
  it("keeps the merged filter reachable when the count timed out", () => {
    withChanges([], null);
    expect(render()).toMatch(
      /<button[^>]*aria-pressed="false"[^>]*>Merged · count unavailable<\/button>/,
    );
  });
  it("shows no count on a branch without merges", () => {
    withChanges([], 0);
    expect(render()).not.toContain("records merged");
  });
  it("links the survivor from a merged record's details", () => {
    const html = renderToStaticMarkup(
      <TooltipProvider>
        <ChangeInspector
          change={member}
          onClose={vi.fn()}
          onShowSurvivor={vi.fn()}
        />
      </TooltipProvider>,
    );
    expect(html).toContain("Merged into");
    expect(html).toMatch(/<button[^>]*>Lakeshore Tech Bulldogs<\/button>/);
  });
  it("counts absorbed records in a survivor's details", () => {
    const html = renderToStaticMarkup(
      <TooltipProvider>
        <ChangeInspector change={survivor} onClose={vi.fn()} />
      </TooltipProvider>,
    );
    expect(html).toContain("3 records merged into this one");
  });
});

describe("branch review presentation hygiene", () => {
  it("strips internal rebase snapshots and formats lifecycle and hash names cleanly", () => {
    const appChange = {
      id: "app-change",
      branch_id: "branch",
      resource_kind: "app_workspace",
      resource_id: "app-1",
      logical_resource_id: "app-1",
      display_name: "Acme Internal Ops",
      change_type: "updated",
      state: "untracked",
      staged: false,
      summary: null,
      before_fingerprint: "prev-fp",
      after_fingerprint: "next-fp",
      committed_fingerprint: null,
      details: {
        source: "branch_write_guard",
        base_snapshot: {
          source_files: { "src/App.tsx": "RAW_SOURCE_SHOULD_NOT_APPEAR" },
        },
        base_fingerprint: "raw-base-fp",
        row_fingerprint: "raw-row-fp",
        source_asset_id: "a0000152-0000-4000-b000-000000000152",
        source_asset_kind: "ontology_operation",
        entity_type: "person",
        lifecycle_action: "archive",
      },
      created_at: "2026-12-12T00:00:00Z",
      updated_at: "2026-12-12T00:00:00Z",
    } as unknown as ProjectBranchChange;
    const html = renderToStaticMarkup(
      <TooltipProvider>
        <ChangeInspector change={appChange} onClose={vi.fn()} />
      </TooltipProvider>,
    );
    expect(html).not.toContain("RAW_SOURCE_SHOULD_NOT_APPEAR");
    expect(html).not.toContain("branch_write_guard");
    expect(html).not.toContain("Base Snapshot");
    expect(html).not.toContain("a0000152-0000-4000-b000-000000000152");
    expect(html).toContain("Archived on this branch");
    expect(html).toContain("Record type");
    expect(html).toContain("Person");
  });

  it("replaces raw graph projection hashes and explains hidden-by-access counts", () => {
    const rawHash =
      "0120e913a7e284e58043b33fe8a5355d552f73ac9f99b6a53620b32d8fc8c22e";
    const next = state();
    vi.mocked(useBranchReview).mockReturnValue({
      ...next,
      review: {
        ...next.review,
        hidden_changes: 5,
        changes: [
          {
            id: "proj-1",
            branch_id: "branch",
            resource_kind: "network_graph_projection",
            resource_id: "proj-res",
            logical_resource_id: "proj-res",
            display_name: rawHash,
            change_type: "created",
            state: "untracked",
            staged: false,
            summary: null,
            before_fingerprint: null,
            after_fingerprint: "a",
            committed_fingerprint: null,
            details: { lifecycle_action: "archive" },
            created_at: "2026-12-12T00:00:00Z",
            updated_at: "2026-12-12T00:00:00Z",
          },
        ],
      },
    });
    const html = render();
    expect(html).not.toContain(rawHash);
    expect(html).toContain("Network graph cache");
    expect(html).toContain("Archived on branch");
    expect(html).toContain("5 hidden by access rules");
  });

  it("keeps review checks collapsed to a one-line summary by default so changes get the screen", () => {
    const next = state();
    vi.mocked(useBranchReview).mockReturnValue({
      ...next,
      review: {
        ...next.review,
        checks: [
          {
            name: "foreign_link_targets",
            status: "passed",
            detail: "Every link into another project still has its target",
          },
          {
            name: "parallel_relationship_types",
            status: "failed",
            detail: "3 new relationship type(s) share endpoints with Main.",
            examples: ["athlete_contact (person -> person) overlaps Main"],
            count: 3,
            reconcilable: true,
          },
        ],
      },
    });
    const html = render();
    expect(html).toContain("1 check failed");
    expect(html).toContain("1 passed");
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain(
      "Every link into another project still has its target",
    );
  });
});
