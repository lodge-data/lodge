import {
  IconArrowBackUp,
  IconGitBranch,
  IconGitBranchDeleted,
  IconLogin2,
  IconPlus,
  IconRefresh,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { GroupLabel } from "@/components/ui/group-label";
import { CREATE_FAB_CLASS } from "@/components/ui/create-fab";
import { IconAction } from "@/components/ui/icon-action";
import { Input } from "@/components/ui/input";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { Toolbar, ToolbarActions } from "@/components/ui/toolbar";

import { BranchListItem } from "./BranchListItem";
import { useProjectBranch } from "./ProjectBranchContext";
import { ProjectBranchChanges } from "./ProjectBranchChanges";
import { branchApi, type ProjectBranch } from "./api";
import {
  formatChangeSummary,
  formatRelativeActivity,
} from "./branchCollabSummary";
import { branchStatusTone } from "./branchVisuals";
import { useI18n } from "@/lib/i18n";
import { handedPrompt } from "@/modules/research-agent/handedPrompt";

export function BranchesPage() {
  const { t: i18nT } = useI18n();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const requestedBranchId = searchParams.get("branch");
  const { projectId } = useParams<{ projectId: string }>();
  const {
    canManage,
    activeEnvironment,
    enterBranch,
    createBranch,
    refreshEnvironments,
  } = useProjectBranch();
  const selectionKey = `lodge.branchInspection.${projectId}`;
  const [selectedId, setSelectedId] = useState(
    () =>
      requestedBranchId ??
      sessionStorage.getItem(selectionKey) ??
      activeEnvironment?.id,
  );
  const [environments, setEnvironments] = useState<ProjectBranch[]>([]);
  const [error, setError] = useState<string>();
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleted, setDeleted] = useState<ProjectBranch[]>([]);
  const [creating, setCreating] = useState(false);
  const [deletedOpen, setDeletedOpen] = useState(true);
  const selected = environments.find((branch) => branch.id === selectedId);
  const selectedCheckedOut =
    selected !== undefined && activeEnvironment?.id === selected.id;

  const refreshAll = useCallback(
    async (signal?: AbortSignal) => {
      if (!projectId) return [];
      const branches = await branchApi.list(projectId, true, signal);
      if (signal?.aborted) return [];
      setEnvironments(branches.filter((branch) => branch.status !== "deleted"));
      setDeleted(
        branches.filter(
          (branch) => branch.status === "deleted" && branch.archived_at,
        ),
      );
      setError(undefined);
      return branches;
    },
    [projectId],
  );

  const refreshAfterAction = useCallback(async () => {
    await refreshAll();
    await refreshEnvironments();
  }, [refreshAll, refreshEnvironments]);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void refreshAll(controller.signal).catch((error) => {
        if (controller.signal.aborted) return;
        setError(
          error instanceof Error
            ? error.message
            : i18nT("Branches could not be loaded"),
        );
      });
    }, 0);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [i18nT, refreshAll]);

  useEffect(() => {
    if (requestedBranchId) setSelectedId(requestedBranchId);
  }, [requestedBranchId]);

  useEffect(() => {
    if (selectedId) sessionStorage.setItem(selectionKey, selectedId);
  }, [selectedId, selectionKey]);

  const create = async () => {
    if (!canManage || busy || !newName.trim()) return;
    setBusy(true);
    try {
      const branch = await createBranch(newName.trim());
      setNewName("");
      setCreating(false);
      setSelectedId(branch.id);
      await refreshAll();
    } catch (error) {
      setError(
        error instanceof Error
          ? error.message
          : i18nT("Branch creation failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  const reload = () =>
    void refreshAll().catch((error: unknown) =>
      setError(
        error instanceof Error
          ? error.message
          : i18nT("Branches could not be loaded"),
      ),
    );

  const cancelCreate = () => {
    setCreating(false);
    setNewName("");
  };

  const restore = async (branch: ProjectBranch) => {
    if (!canManage || busy) return;
    setBusy(true);
    try {
      const restored = await branchApi.restore(branch.id);
      await refreshAll();
      setSelectedId(restored.id);
      toast.success(i18nT("Restored {value0}", { value0: restored.name }));
    } catch (error) {
      setError(
        error instanceof Error ? error.message : i18nT("Branch restore failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  if (!projectId) return null;
  return (
    <div className="@container flex h-full min-h-0 min-w-0 overflow-hidden">
      <aside
        aria-label={i18nT("Branches")}
        className="flex w-44 shrink-0 flex-col border-r bg-surface-sunken @min-[700px]:w-64 @min-[1000px]:w-72"
      >
        {canManage ? (
          <div className="px-3 pb-2 pt-3">
            {creating ? (
              <form
                className="space-y-2 rounded-2xl border bg-background p-2 shadow-sm"
                onSubmit={(event) => {
                  event.preventDefault();
                  void create();
                }}
              >
                <Input
                  autoFocus
                  aria-label={i18nT("Branch name")}
                  value={newName}
                  onChange={(event) => setNewName(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Escape") cancelCreate();
                  }}
                  placeholder={i18nT("Branch name")}
                  className="h-8 rounded-full text-label"
                />
                <div className="flex items-center justify-end gap-1">
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={cancelCreate}
                  >
                    {i18nT("Cancel")}
                  </Button>
                  <Button
                    type="submit"
                    size="sm"
                    disabled={busy || !newName.trim()}
                  >
                    {i18nT("Create")}
                  </Button>
                </div>
              </form>
            ) : (
              <button
                type="button"
                className={CREATE_FAB_CLASS}
                disabled={busy}
                onClick={() => setCreating(true)}
              >
                <IconPlus size={22} />
                {i18nT("New branch")}
              </button>
            )}
          </div>
        ) : null}
        <div className="flex items-center pr-2 pt-1">
          <GroupLabel className="min-w-0 flex-1">
            {i18nT("Branches")}
          </GroupLabel>
          <IconAction
            size="compact"
            label={i18nT("Refresh branches")}
            onClick={reload}
          >
            <IconRefresh size={16} />
          </IconAction>
        </div>
        {error ? (
          <div className="px-3 pb-2">
            <ErrorNote>{error}</ErrorNote>
          </div>
        ) : null}
        <nav
          aria-label={i18nT("Project branches")}
          className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2"
        >
          {environments.map((branch) => (
            <BranchListItem
              key={branch.id}
              branch={branch}
              current={activeEnvironment?.id === branch.id}
              selected={selectedId === branch.id}
              onSelect={() => setSelectedId(branch.id)}
            />
          ))}
          {!environments.length && !error ? (
            <p className="px-3 py-2 text-label text-muted-foreground">
              {i18nT("No branches yet.")}
            </p>
          ) : null}
          {deleted.length ? (
            <div className="pt-3">
              <GroupLabel
                expanded={deletedOpen}
                onToggle={() => setDeletedOpen((open) => !open)}
              >
                {i18nT("Deleted")}
              </GroupLabel>
              {deletedOpen
                ? deleted.map((branch) => (
                    <div
                      key={branch.id}
                      className="group/row flex h-9 w-full min-w-0 items-center gap-2.5 rounded-full pl-3 pr-1 text-label text-muted-foreground hover:bg-surface-hover"
                    >
                      <IconGitBranchDeleted
                        size={18}
                        className="shrink-0"
                        aria-hidden
                      />
                      <span
                        className="min-w-0 flex-1 truncate"
                        title={branch.name}
                      >
                        {branch.name}
                      </span>
                      <IconAction
                        size="compact"
                        label={i18nT("Restore {value0}", {
                          value0: branch.name,
                        })}
                        tooltip={i18nT("Restore")}
                        disabled={busy || !canManage}
                        onClick={() => void restore(branch)}
                      >
                        <IconArrowBackUp size={16} />
                      </IconAction>
                    </div>
                  ))
                : null}
            </div>
          ) : null}
        </nav>
      </aside>
      <main className="flex min-w-0 flex-1 flex-col">
        {selected ? (
          <div className="flex h-full min-h-0 flex-col">
            <Toolbar
              label={i18nT("Branch controls")}
              density="compact"
              className="min-h-10 border-b px-3"
            >
              <IconGitBranch
                size={20}
                className="shrink-0 text-muted-foreground"
                aria-hidden
              />
              <h2
                className="min-w-0 max-w-full truncate px-1 text-body font-medium"
                title={selected.name}
              >
                {selected.name}
              </h2>
              <Pill
                tone={branchStatusTone(selected.status)}
                className="capitalize"
              >
                {selected.status}
              </Pill>
              <Pill
                tone={selectedCheckedOut ? "accent" : "neutral"}
                className="hidden @min-[600px]:inline-flex"
              >
                {selected.status === "merged"
                  ? i18nT("Merged · read-only")
                  : selectedCheckedOut
                    ? i18nT("Checked out")
                    : i18nT("Not checked out")}
              </Pill>
              {selected.created_by_name || selected.last_activity_at ? (
                <span className="hidden min-w-0 truncate text-caption text-muted-foreground @min-[760px]:inline">
                  {[
                    selected.created_by_name,
                    formatRelativeActivity(
                      selected.last_activity_at ?? selected.updated_at,
                    ),
                    selected.status === "active"
                      ? formatChangeSummary(
                          selected.change_counts,
                          selected.total_changes,
                        )
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              ) : null}
              {selected.overlapping_branch_names?.length ? (
                <Pill tone="warn" className="hidden @min-[900px]:inline-flex">
                  {selected.overlapping_branch_names.length === 1
                    ? i18nT("Overlaps {value0}", {
                        value0: selected.overlapping_branch_names[0],
                      })
                    : i18nT("Overlaps {value0} branches", {
                        value0: selected.overlapping_branch_names.length,
                      })}
                </Pill>
              ) : null}
              <ToolbarActions>
                {canManage &&
                selected.status === "active" &&
                !selectedCheckedOut ? (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() =>
                      void enterBranch(selected.id).catch((error: unknown) =>
                        setError(
                          error instanceof Error
                            ? error.message
                            : i18nT("Failed to open branch"),
                        ),
                      )
                    }
                  >
                    <IconLogin2 size={16} />
                    {i18nT("Check out")}
                  </Button>
                ) : null}
              </ToolbarActions>
            </Toolbar>
            <ProjectBranchChanges
              key={selected.id}
              environment={selected}
              onEnvironmentChanged={refreshAfterAction}
              onReconcile={(prompt) => {
                if (!projectId) return;
                const open = () =>
                  navigate(
                    `/projects/${projectId}/research?q=${encodeURIComponent(prompt)}`,
                    { state: handedPrompt(prompt) },
                  );
                if (selectedCheckedOut) {
                  open();
                  return;
                }
                void enterBranch(selected.id)
                  .then(open)
                  .catch((err: unknown) =>
                    setError(
                      err instanceof Error
                        ? err.message
                        : i18nT("Failed to open branch"),
                    ),
                  );
              }}
            />
          </div>
        ) : (
          <EmptyState
            variant="page"
            density="compact"
            icon={IconGitBranch}
            title={i18nT("Select or create a branch.")}
            description={i18nT(
              "Branches hold changes apart from Main until you check and merge them.",
            )}
          />
        )}
      </main>
    </div>
  );
}
