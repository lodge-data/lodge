import { apiFetch } from "@/api/client";

export interface ProjectBranchTouchedResource {
  resource_kind: string;
  resource_id: string;
  logical_resource_id: string;
  display_name: string;
  change_type: string;
}

export interface ProjectBranch {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  status: string;
  created_by?: string | null;
  created_by_name?: string | null;
  proposed_at: string | null;
  proposed_by: string | null;
  merged_at: string | null;
  merged_by: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  last_activity_at?: string | null;
  total_changes?: number;
  uncommitted_changes?: number;
  commit_count?: number;
  change_counts?: Record<string, number>;
  active_run_action?: string | null;
  active_agent_count?: number;
  touched_resources?: ProjectBranchTouchedResource[];
  overlapping_branch_names?: string[];
}

export interface ProjectBranchChange {
  id: string;
  branch_id: string;
  resource_kind: string;
  resource_id: string;
  logical_resource_id: string;
  display_name: string;
  change_type: string;
  state: "untracked" | "modified" | "deleted" | "staged" | "committed";
  staged: boolean;
  summary: string | null;
  before_fingerprint: string | null;
  after_fingerprint: string | null;
  committed_fingerprint: string | null;
  details: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  /** What identity resolution did to this entity; absent when no merge touched it. */
  merge?: BranchChangeMerge | null;
  /** External source cells this branch edit will update when merged into Main. */
  source_writebacks?: BranchChangeSourceWriteback[];
}

export interface BranchChangeSourceWriteback {
  id: string;
  property_name: string;
  location: string | null;
  location_url?: string | null;
  connector_type: string | null;
  read_value: unknown;
  lodge_value: unknown;
  source_value: unknown;
  reason: string | null;
}

export interface BranchChangeSurvivor {
  entity_id: string;
  display_name: string;
  /** The survivor's own change on this branch, when it has one. */
  change_id: string | null;
}

export interface BranchChangeMerge {
  /** The record this one was merged into. */
  merged_into: BranchChangeSurvivor | null;
  /** Merged into a record the reader cannot open, which is not named. */
  merged_into_hidden: boolean;
  /** How many records were merged into this one. */
  absorbed_count: number;
}

export interface ProjectBranchCommit {
  id: string;
  branch_id: string;
  parent_commit_id: string | null;
  message: string;
  tree_fingerprint: string;
  created_by: string | null;
  created_at: string;
}

export interface BranchResolutionRebaseRun {
  run_id: string;
  status: string;
}

/** The fields of a resolution run the branch review reads. */
export interface BranchResolutionRun {
  id: string;
  status: string;
  error_text: string | null;
}

export interface ProjectBranchRun {
  id: string;
  project_id: string;
  branch_id: string;
  action:
    | "merge"
    | "delete"
    | "stage"
    | "unstage"
    | "commit"
    | "revert"
    | "rebase"
    | "recover_leftovers";
  status: string;
  stage: string;
  progress: Record<string, unknown>;
  report: Record<string, unknown>;
  error: string | null;
  cancel_requested: boolean;
  requested_by: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  health: ProjectBranchRunHealth | null;
  /** A merge's post-merge check; null for other actions and older runs. */
  verification?: MergeVerification | null;
  /** True when report, error and verification are withheld from this reader. */
  withheld?: boolean;
}

/** Whether Main shows, after a merge, what the branch showed before it. */
export interface MergeVerification {
  status: "pending" | "verified" | "differences" | "error" | "interrupted";
  checked_at: string | null;
  complete: boolean | null;
  sampled_entities: number;
  compared_entities: number;
  difference_count: number;
  differences: string[];
  reference_problems: string[];
  residual_rows: number;
  error: string | null;
}

/** The lifecycle half of a run, on the one shared backend implementation. */
export interface ProjectBranchRunHealth {
  phase: "queued" | "running" | "stalled" | "terminal" | "other";
  stalled: boolean;
  lease_live: boolean;
  seconds_since_progress: number | null;
  seconds_since_heartbeat: number | null;
  deadline_at: string | null;
  seconds_remaining: number | null;
  attempt_count: number;
  max_attempts: number;
  blocked_reason: string | null;
  failure_kind: string | null;
  work_units_done: number;
  work_units_total: number | null;
  work_unit: string;
}

export interface ProjectBranchReviewCheck {
  name: string;
  status: string;
  detail: string;
  examples?: string[];
  count?: number;
  informational?: boolean;
  reconcilable?: boolean;
  acknowledged?: boolean;
}

export interface ProjectBranchReview {
  ready: boolean;
  commit_id: string | null;
  committed_count: number | null;
  staged_count: number | null;
  untracked_count: number | null;
  modified_count: number | null;
  has_staged: boolean | null;
  has_uncommitted: boolean | null;
  checks_deferred: boolean;
  offset: number;
  has_more: boolean;
  checks: ProjectBranchReviewCheck[];
  changes: ProjectBranchChange[];
  /** Whole-branch count; `changes` is one page of it. */
  total_changes: number | null;
  /** True when total_changes is a display cap, not the real size. */
  total_is_lower_bound: boolean;
  changes_truncated: boolean;
  /** Changes on this page the reader cannot open; null during a name search. */
  hidden_changes?: number | null;
  /** Merged-away entity changes across the whole view; null when the count timed out. */
  merged_changes?: number | null;
  latest_commit: ProjectBranchCommit | null;
  latest_run: ProjectBranchRun | null;
  /** A merged branch only: uncommitted changes its merge left out of Main. */
  merge_leftovers?: MergeLeftovers | null;
}

export interface MergeLeftovers {
  changes: number;
  examples: string[];
  /** The branch they were recovered as; null while they wait to be recovered. */
  recovered_branch_id: string | null;
}

export interface ProjectBranchSwitchLock {
  blocked: boolean;
  active_run_count: number;
  active_goal_count: number;
  message: string | null;
}

export interface BranchChangeQuery {
  limit?: number;
  offset?: number;
  search?: string;
  state?: string;
  kind?: string;
  commit_id?: string;
  /** Only the entity changes identity resolution merged away. */
  merged?: boolean;
}

export function canCheckoutBranch(branch: ProjectBranch): boolean {
  return ["active", "merging", "deleting"].includes(branch.status);
}

export const branchApi = {
  list: (projectId: string, includeDeleted = false, signal?: AbortSignal) =>
    apiFetch<ProjectBranch[]>(
      `/admin/pipelines/branches?project_id=${encodeURIComponent(projectId)}&include_deleted=${includeDeleted}`,
      { signal },
    ),
  listDeleted: async (projectId: string) => {
    const branches = await apiFetch<ProjectBranch[]>(
      `/admin/pipelines/branches?project_id=${encodeURIComponent(projectId)}&include_deleted=true`,
    );
    return branches.filter(
      (branch) => branch.status === "deleted" && branch.archived_at !== null,
    );
  },
  switchLock: (projectId: string, branchId: string | null) => {
    const query = new URLSearchParams({ project_id: projectId });
    if (branchId) query.set("branch_id", branchId);
    return apiFetch<ProjectBranchSwitchLock>(
      `/admin/pipelines/branches/switch-lock?${query.toString()}`,
    );
  },
  stopAgents: (projectId: string, branchId: string | null) => {
    const query = new URLSearchParams({ project_id: projectId });
    if (branchId) query.set("branch_id", branchId);
    return apiFetch<ProjectBranchSwitchLock>(
      `/admin/pipelines/branches/stop-agents?${query.toString()}`,
      { method: "POST" },
    );
  },
  create: (projectId: string, name: string) =>
    apiFetch<ProjectBranch>("/admin/pipelines/branches", {
      method: "POST",
      body: JSON.stringify({ project_id: projectId, name }),
    }),
  review: (
    branchId: string,
    query: BranchChangeQuery = {},
    signal?: AbortSignal,
  ) =>
    apiFetch<ProjectBranchReview>(
      `/admin/pipelines/branches/${branchId}/changes?${new URLSearchParams(
        Object.entries({ limit: 100, offset: 0, ...query })
          .filter(([, value]) => value !== undefined && value !== "")
          .map(([key, value]) => [key, String(value)]),
      )}`,
      { signal },
    ),
  commits: (branchId: string, offset = 0, signal?: AbortSignal) =>
    apiFetch<ProjectBranchCommit[]>(
      `/admin/pipelines/branches/${branchId}/commits?limit=25&offset=${offset}`,
      { signal },
    ),
  stage: (branchId: string, changeId: string, staged: boolean) =>
    apiFetch<ProjectBranchChange>(
      `/admin/pipelines/branches/${branchId}/changes/${changeId}`,
      { method: "PATCH", body: JSON.stringify({ staged }) },
    ),
  /** Starts the background run; its report names the recovered branch. */
  recoverLeftovers: (branchId: string) =>
    apiFetch<ProjectBranchRun>(
      `/admin/pipelines/branches/${branchId}/recover-leftovers`,
      { method: "POST" },
    ),
  /** Queues a resolution run that rebuilds the branch's identity resolution on Main's current revision. */
  rebaseResolution: (branchId: string) =>
    apiFetch<BranchResolutionRebaseRun>(
      `/admin/pipelines/branches/${branchId}/resolution-rebase`,
      { method: "POST" },
    ),
  resolutionRun: (runId: string, signal?: AbortSignal) =>
    apiFetch<BranchResolutionRun>(`/admin/entity-resolution-runs/${runId}`, {
      signal,
    }),
  commit: (branchId: string, message: string) =>
    apiFetch<ProjectBranchCommit>(
      `/admin/pipelines/branches/${branchId}/commits`,
      {
        method: "POST",
        body: JSON.stringify({ message }),
      },
    ),
  start: (
    branchId: string,
    action: ProjectBranchRun["action"],
    confirmCommitted = false,
    message?: string,
    selection?: {
      change_ids: string[];
      expected_commit_id: string;
      resolutions?: Record<
        string,
        Record<string, string> & {
          keep: "branch" | "main";
          main_fingerprint: string;
        }
      >;
    },
    /** Merge only: the exact number of uncommitted changes left on the branch. */
    leaveUncommitted?: number,
    /** Merge only: explicit acknowledgement of structural overlap warnings. */
    acknowledgeOverlaps?: boolean,
  ) =>
    apiFetch<ProjectBranchRun>(
      `/admin/pipelines/branches/${branchId}/merge-runs`,
      {
        method: "POST",
        body: JSON.stringify({
          action,
          confirm_committed: confirmCommitted,
          message,
          ...selection,
          ...(leaveUncommitted ? { leave_uncommitted: leaveUncommitted } : {}),
          ...(acknowledgeOverlaps ? { acknowledge_overlaps: true } : {}),
        }),
      },
    ),
  restore: (branchId: string) =>
    apiFetch<ProjectBranch>(`/admin/pipelines/branches/${branchId}/restore`, {
      method: "POST",
    }),
  run: (runId: string, signal?: AbortSignal) =>
    apiFetch<ProjectBranchRun>(`/admin/pipelines/branch-runs/${runId}`, {
      signal,
    }),
  cancel: (runId: string) =>
    apiFetch<ProjectBranchRun>(`/admin/pipelines/branch-runs/${runId}/cancel`, {
      method: "POST",
    }),
};
