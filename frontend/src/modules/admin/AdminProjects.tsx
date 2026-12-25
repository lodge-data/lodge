import {
  IconArrowsExchange,
  IconEdit,
  IconFolder,
  IconLoader2,
  IconPlus,
  IconRefresh,
  IconTrash,
  IconUsers,
} from "@tabler/icons-react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";

import { useAdminProjectDeletion } from "./useAdminProjectDeletion";
import { apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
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
import { Separator } from "@/components/ui/separator";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import {
  atPlanLimit,
  PlanLimitNotice,
  usePlanLimits,
} from "@/components/PlanLimitNotice";
import { MoveProjectToTenantDialog } from "@/modules/admin/MoveProjectToTenantDialog";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { formatDateTime, formatNumber, formatRelativeAge } from "@/lib/format";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  useAdminProjects,
  compareProjects,
  type Project,
  type SortKey,
} from "./useAdminProjects";
import {
  ActionTooltip,
  IconAction,
  ComplianceBadges,
} from "./adminProjectPresentation";

export function AdminProjects() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const {
    projects,
    loading,
    inventoryReady,
    inventoryLoading,
    load,
    loadError,
  } = useAdminProjects();
  const [showCreate, setShowCreate] = useState(false);
  const [editing, setEditing] = useState<Project | null>(null);
  const [draftName, setDraftName] = useState("");
  const [draftDescription, setDraftDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{
    key: SortKey;
    direction: DataTableSortDirection;
  }>({ key: "updated_at", direction: "desc" });
  // System-admin only: move a project (and all its data) to another tenant.
  const isSystemAdmin = useIsSystemAdmin();
  const { can } = useAdminCan();
  const { tenants, error: tenantsError } = useAdminTenants(isSystemAdmin);
  const [moving, setMoving] = useState<Project | null>(null);
  const creatingProject = showCreate && editing === null;
  const planLimits = usePlanLimits(creatingProject);
  const projectsFull = creatingProject && atPlanLimit(planLimits, "projects");

  const openCreate = () => {
    setEditing(null);
    setDraftName("");
    setDraftDescription("");
    setShowCreate(true);
  };

  const openEdit = (project: Project) => {
    setEditing(project);
    setDraftName(project.name);
    setDraftDescription(project.description ?? "");
    setShowCreate(true);
  };

  const closeDialog = () => {
    setShowCreate(false);
    setEditing(null);
    setDraftName("");
    setDraftDescription("");
    setError(null);
  };

  const handleSave = async () => {
    const name = draftName.trim();
    if (!name || projectsFull) return;
    setSaving(true);
    setError(null);
    try {
      const body = JSON.stringify({
        name,
        description: draftDescription.trim() || null,
      });
      if (editing) {
        await apiFetch<Project>(`/projects/${editing.id}`, {
          method: "PUT",
          body,
        });
        toast.success(i18nT("Project updated"));
      } else {
        await apiFetch<Project>("/projects", {
          method: "POST",
          body,
        });
        toast.success(i18nT("Project created"));
      }
      closeDialog();
      await load();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Save failed"),
      );
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = useAdminProjectDeletion(load);  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const filtered = projects.filter((project) => {
      if (!needle) return true;
      return [
        project.name,
        project.description ?? "",
        project.owner_display_name ?? "",
        project.owner_email ?? "",
        project.id,
        project.tenant_id ?? "",
      ]
        .join(" ")
        .toLowerCase()
        .includes(needle);
    });
    return [...filtered].sort((a, b) =>
      compareProjects(a, b, sort.key, sort.direction),
    );
  }, [projects, search, sort]);

  const totals = useMemo(
    () => ({
      projects: projects.length,
      activeAssets: projects.reduce((sum, p) => sum + p.active_asset_count, 0),
      archivedAssets: projects.reduce(
        (sum, p) => sum + p.archived_asset_count,
        0,
      ),
    }),
    [projects],
  );

  const columns = useMemo<DataTableColumn<Project>[]>(
    () => [
      {
        key: "name",
        header: defineSourceText("Project"),
        sortable: true,
        cell: (project) => (
          <div className="min-w-0">
            {project.can_open ? (
              <Link
                to={`/projects/${project.id}/workspace`}
                className="truncate font-medium text-foreground hover:underline"
                title={project.name}
              >
                {project.name}
              </Link>
            ) : (
              <span
                className="truncate font-medium text-foreground"
                title={project.name}
              >
                {project.name}
              </span>
            )}
            <div className="mt-0.5 line-clamp-2 max-w-lg text-caption text-muted-foreground">
              {project.description || i18nT("No description")}
            </div>
            <div className="mt-1 font-mono text-caption text-muted-foreground">
              {project.id.slice(0, 8)}
              {project.tenant_id
                ? i18nT("· tenant {value0}", {
                    value0: project.tenant_id.slice(0, 8),
                  })
                : ""}
            </div>
          </div>
        ),
      },
      {
        key: "owner",
        header: defineSourceText("Owner"),
        sortable: true,
        cell: (project) => (
          <div className="min-w-0">
            <div className="truncate">
              {project.owner_display_name ?? i18nT("Unknown owner")}
            </div>
            <div className="truncate text-caption text-muted-foreground">
              {project.owner_email ?? project.owner_id.slice(0, 8)}
            </div>
          </div>
        ),
      },
      {
        key: "member_count",
        header: defineSourceText("People"),
        sortable: inventoryReady,
        align: "right",
        cell: (project) => (
          <div className="text-right">
            <div className="font-medium">
              {inventoryReady ? formatNumber(project.member_count + 1) : "—"}
            </div>
            <div className="text-caption text-muted-foreground">
              {inventoryReady ? i18nT("incl. owner") : ""}
            </div>
          </div>
        ),
      },
      {
        key: "active_asset_count",
        header: defineSourceText("Assets"),
        sortable: inventoryReady,
        align: "right",
        cell: (project) => (
          <div className="text-right">
            <div className="font-medium">
              {inventoryReady ? formatNumber(project.active_asset_count) : "—"}
            </div>
            {project.archived_asset_count > 0 && (
              <div className="text-caption text-muted-foreground">
                {i18nRich("{value0} archived", {
                  value0: formatNumber(project.archived_asset_count),
                })}
              </div>
            )}
          </div>
        ),
      },
      {
        key: "compliance",
        header: defineSourceText("Flags"),
        cell: (project) => <ComplianceBadges project={project} />,
      },
      {
        key: "updated_at",
        header: defineSourceText("Updated"),
        sortable: true,
        cell: (project) => (
          <div
            className="text-muted-foreground"
            title={formatDateTime(project.updated_at)}
          >
            {formatRelativeAge(project.updated_at)}
            {project.last_activity_at && (
              <div
                className="text-caption"
                title={i18nT("Last activity: {value0}", {
                  value0: formatDateTime(project.last_activity_at),
                })}
              >
                {i18nRich("activity {value0}", {
                  value0: formatRelativeAge(project.last_activity_at),
                })}
              </div>
            )}
          </div>
        ),
      },
    ],
    [i18nRich, i18nT, inventoryReady],
  );
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconFolder className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Projects")}
          </h1>
          {inventoryReady ? (
            i18nRich(
              "<tag0> {value0} projects · {value1} active assets {value2} </tag0>",
              {
                value0: formatNumber(totals.projects),
                value1: formatNumber(totals.activeAssets),
                value2:
                  totals.archivedAssets > 0
                    ? i18nT(" · {count} archived", {
                        count: formatNumber(totals.archivedAssets),
                      })
                    : "",
                tag0: (chunks) => (
                  <span className="text-xs text-muted-foreground">
                    {chunks}
                  </span>
                ),
              },
            )
          ) : (
            <span className="text-xs text-muted-foreground" role="status">
              {loading
                ? i18nT("Loading...")
                : i18nT("{count} projects", {
                    count: formatNumber(totals.projects),
                  })}
              {inventoryLoading && ` · ${i18nT("Loading counts...")}`}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={load} disabled={loading}>
            <IconRefresh
              size={14}
              className={loading || inventoryLoading ? "animate-spin" : ""}
            />
            {i18nT("Refresh")}
          </Button>
          {can("tenant.settings.write") && (
            <Button size="sm" onClick={openCreate}>
              <IconPlus size={14} />
              {i18nT("New project")}
            </Button>
          )}
        </div>
      </div>
      <Separator />

      {(error || loadError) && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error || loadError}
        </div>
      )}

      <div className="min-h-0 flex-1 p-3">
        <div className="h-full overflow-hidden rounded border border-border">
          <DataTable
            columns={columns}
            rows={rows}
            rowKey={(project) => project.id}
            loading={loading}
            emptyState={
              projects.length === 0
                ? "No projects yet"
                : "No projects match the current search."
            }
            search={{
              value: search,
              onChange: setSearch,
              placeholder: i18nT("Search projects, owners, tenants..."),
            }}
            sort={{
              value: sort,
              onChange: (next) => setSort(next as typeof sort),
            }}
            rowActions={(project) => (
              <div className="flex flex-wrap justify-end gap-1">
                {project.can_open && (
                  <IconAction
                    to={`/projects/${project.id}/workspace`}
                    label={defineSourceText("Open workspace")}
                    icon={<IconFolder size={13} />}
                  />
                )}
                {project.can_view_members && (
                  <IconAction
                    to={`/projects/${project.id}/members`}
                    label={defineSourceText("Members")}
                    icon={<IconUsers size={13} />}
                  />
                )}
                {project.can_edit && (
                  <ActionTooltip label={defineSourceText("Edit project")}>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => openEdit(project)}
                      aria-label={i18nT("Edit {value0}", {
                        value0: project.name,
                      })}
                    >
                      <IconEdit size={13} />
                    </Button>
                  </ActionTooltip>
                )}
                {isSystemAdmin && (
                  <ActionTooltip label={defineSourceText("Move to tenant")}>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setMoving(project)}
                      aria-label={i18nT("Move {value0} to a tenant", {
                        value0: project.name,
                      })}
                    >
                      <IconArrowsExchange size={13} />
                    </Button>
                  </ActionTooltip>
                )}
                {project.can_delete && (
                  <ActionTooltip label={defineSourceText("Delete project")}>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => handleDelete(project)}
                      aria-label={i18nT("Delete {value0}", {
                        value0: project.name,
                      })}
                      className="text-muted-foreground hover:text-destructive"
                    >
                      <IconTrash size={13} />
                    </Button>
                  </ActionTooltip>
                )}
              </div>
            )}
          />
        </div>
      </div>

      <Dialog
        open={showCreate}
        onOpenChange={(open) => (!open ? closeDialog() : setShowCreate(true))}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>
              {editing ? i18nT("Edit Project") : i18nT("Create Project")}
            </DialogTitle>
            <DialogDescription>
              {i18nT(
                "Projects scope assets, members, compliance flags, and audit events.",
              )}
            </DialogDescription>
          </DialogHeader>
          {creatingProject ? (
            <PlanLimitNotice limits={planLimits} resource="projects" />
          ) : null}
          <div className="space-y-3">
            <Input
              type="text"
              value={draftName}
              onChange={(event) => setDraftName(event.target.value)}
              onKeyDown={(event) => event.key === "Enter" && handleSave()}
              placeholder={i18nT("Project name")}
              autoFocus
            />
            <textarea
              value={draftDescription}
              onChange={(event) => setDraftDescription(event.target.value)}
              placeholder={i18nT("Description")}
              className="min-h-24 w-full rounded border border-border bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring/50"
            />
          </div>
          {error && <div className="text-xs text-destructive">{error}</div>}
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={closeDialog}>
              {i18nT("Cancel")}
            </Button>
            <Button
              size="sm"
              onClick={handleSave}
              disabled={!draftName.trim() || saving || projectsFull}
            >
              {saving && <IconLoader2 className="h-3.5 w-3.5 animate-spin" />}
              {editing ? i18nT("Save") : i18nT("Create")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <MoveProjectToTenantDialog
        project={moving}
        tenants={tenants}
        tenantsError={tenantsError}
        onClose={() => setMoving(null)}
        onMoved={() => {
          void load();
        }}
      />
    </div>
  );
}
