import {
  IconCheck,
  IconChevronDown,
  IconFolder,
  IconPlus,
  IconTrash,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  arrangeProjects,
  readRecentProjectIds,
  rememberRecentProject,
  SEARCH_THRESHOLD,
} from "./projectSwitcherOrder";
import { showErrorToast } from "@/lib/toastBus";
import {
  atPlanLimit,
  PlanLimitNotice,
  usePlanLimits,
} from "@/components/PlanLimitNotice";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface ProjectSwitcherMenuProps {
  readOnly: boolean;
  initialOpen: boolean;
}

export function ProjectSwitcherMenu({
  readOnly,
  initialOpen,
}: ProjectSwitcherMenuProps) {
  const { t: i18nT } = useI18n();
  const {
    projects,
    projectsLoaded,
    activeProject,
    activeProjectId,
    loading,
    switchProject,
    createProject,
    deleteProject,
    refresh,
  } = useActiveProject();
  const navigate = useNavigate();
  const confirm = useConfirm();
  const [open, setOpen] = useState(initialOpen);
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const planLimits = usePlanLimits(showCreate);
  const projectsFull = atPlanLimit(planLimits, "projects");
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [recentIds, setRecentIds] = useState<string[]>(readRecentProjectIds);

  const switchAndNavigate = (id: string) => {
    rememberRecentProject(id);
    switchProject(id);
    navigate(`/projects/${id}/home`);
  };

  const showSearch = projects.length > SEARCH_THRESHOLD;
  const { recent, rest } = useMemo(
    () =>
      arrangeProjects(projects, {
        query,
        recentIds,
        activeId: activeProject?.id,
        showRecent: showSearch,
      }),
    [projects, query, recentIds, activeProject, showSearch],
  );

  const sectionLabel = (text: string) => (
    <div className="px-2 pb-1 pt-2 text-caption font-medium uppercase tracking-wider text-muted-foreground">
      {text}
    </div>
  );

  const projectItem = (project: (typeof projects)[number]) => (
    <DropdownMenuItem
      key={project.id}
      onClick={() => switchAndNavigate(project.id)}
      className="group flex items-center justify-between gap-2 text-sm"
      title={project.name}
    >
      <div className="flex min-w-0 items-start gap-2">
        {project.id === activeProject?.id ? (
          <IconCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        ) : (
          <span className="w-3.5 shrink-0" />
        )}
        <span className="line-clamp-2 break-words">{project.name}</span>
      </div>
      {!readOnly &&
        project.effective_capabilities?.includes("project.delete") && (
          <button
            onClick={(event) => {
              event.stopPropagation();
              void handleDelete(project.id, project.name);
            }}
            className="hidden shrink-0 text-muted-foreground hover:text-destructive group-hover:block"
            title={i18nT("Delete project")}
          >
            <IconTrash className="h-3.5 w-3.5" />
          </button>
        )}
    </DropdownMenuItem>
  );

  const handleCreate = async () => {
    if (!newName.trim() || projectsFull) return;
    setCreating(true);
    setError(null);
    try {
      const project = await createProject(newName.trim());
      setNewName("");
      setShowCreate(false);
      navigate(`/projects/${project.id}/home`);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to create project"),
      );
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = async (id: string, name: string) => {
    if (
      !(await confirm({
        title: defineText('Delete project "{value0}"?', { value0: name }),
        description: i18nT(
          "This permanently deletes the project and its contents in the background. Stopping before records are removed preserves the project; stopping afterward pauses file cleanup.",
        ),
        requireText: name,
        confirmLabel: i18nT("Delete project"),
      }))
    )
      return;
    try {
      await deleteProject(id);
    } catch (err) {
      console.error("Failed to delete project", err);
      showErrorToast(
        err instanceof Error ? err.message : "Failed to delete project",
      );
    }
  };

  const label =
    activeProject?.name ??
    (activeProjectId
      ? defineSourceText("Current project")
      : defineSourceText("No project"));

  return (
    <>
      <DropdownMenu
        open={open}
        onOpenChange={(nextOpen) => {
          setOpen(nextOpen);
          if (nextOpen) {
            setQuery("");
            setRecentIds(readRecentProjectIds());
          }
          if (nextOpen && !projectsLoaded && !loading) void refresh();
        }}
      >
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="sm" className="gap-2 text-sm">
            <IconFolder className="h-4 w-4" />
            <span className="max-w-72 truncate" title={label}>
              {label}
            </span>
            <IconChevronDown className="h-3 w-3 text-muted-foreground" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="start"
          className="w-[22rem] max-w-[calc(100vw-2rem)] p-0"
        >
          {showSearch ? (
            <div className="border-b border-border p-1.5">
              <Input
                autoFocus
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  // The menu's typeahead would steal every letter typed here;
                  // arrows and Escape still reach it to move into the list.
                  if (event.key === "Enter") {
                    event.preventDefault();
                    const first = recent[0] ?? rest[0];
                    if (first) {
                      setOpen(false);
                      switchAndNavigate(first.id);
                    }
                    return;
                  }
                  if (
                    !["ArrowDown", "ArrowUp", "Escape", "Tab"].includes(
                      event.key,
                    )
                  ) {
                    event.stopPropagation();
                  }
                }}
                placeholder={i18nT("Search projects")}
                className="h-8 text-sm"
              />
            </div>
          ) : null}
          <div className="max-h-[min(60vh,28rem)] overflow-y-auto p-1">
            {loading ? (
              <div className="px-2 py-1.5 text-xs text-muted-foreground">
                {i18nT("Loading projects...")}
              </div>
            ) : projects.length === 0 ? (
              <div className="px-2 py-1.5 text-xs text-muted-foreground">
                {i18nT("No projects yet")}
              </div>
            ) : recent.length === 0 && rest.length === 0 ? (
              <div className="px-2 py-1.5 text-xs text-muted-foreground">
                {i18nT("No projects match")}
              </div>
            ) : (
              <>
                {recent.length > 0 ? (
                  <>
                    {sectionLabel(i18nT("Recent"))}
                    {recent.map(projectItem)}
                    {rest.length > 0
                      ? sectionLabel(i18nT("All projects"))
                      : null}
                  </>
                ) : query ? null : (
                  sectionLabel(i18nT("Projects"))
                )}
                {rest.map(projectItem)}
              </>
            )}
          </div>
          {!readOnly && (
            <div className="p-1 pt-0">
              <DropdownMenuSeparator />
              <DropdownMenuItem
                onClick={(event) => {
                  event.preventDefault();
                  setShowCreate(true);
                }}
                className="gap-2 text-sm"
              >
                <IconPlus className="h-3.5 w-3.5" />
                {i18nT("New project")}
              </DropdownMenuItem>
            </div>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog
        open={showCreate}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setShowCreate(false);
            setNewName("");
            setError(null);
          }
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{i18nT("Create Project")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Projects group related research workspaces and assets together.",
              )}
            </DialogDescription>
          </DialogHeader>
          <PlanLimitNotice limits={planLimits} resource="projects" />
          <Input
            type="text"
            value={newName}
            onChange={(event) => setNewName(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && void handleCreate()}
            placeholder={i18nT("Project name")}
            autoFocus
          />
          {error && <div className="text-xs text-destructive">{error}</div>}
          <DialogFooter>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setShowCreate(false);
                setNewName("");
                setError(null);
              }}
            >
              {i18nT("Cancel")}
            </Button>
            <Button
              size="sm"
              onClick={() => void handleCreate()}
              disabled={!newName.trim() || creating || projectsFull}
            >
              {creating ? i18nT("Creating...") : i18nT("Create")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
