import { IconFolderCheck, IconTrash } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { formatTimestamp } from "@/lib/formatTimestamp";
import { cn } from "@/lib/utils";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import { useConfirm } from "@/providers/ConfirmProvider";
import { ActionTooltip } from "./AdminGroupsComponents";
import type { Group, GroupProjectGrant } from "./AdminGroups";

/** The fields of GET /projects this panel reads. */
interface ProjectOption {
  id: string;
  name: string;
  tenant_id: string | null;
  effective_capabilities: string[];
}

interface RoleOption {
  id: string;
  name: string;
  builtin: boolean;
}

/** Mirrors backend/api/groups/schemas.py:ProjectGroupGrantListResponse. */
interface ProjectGrantOptions {
  role_options: RoleOption[];
}

const roleOptionsPath = (projectId: string) =>
  `/projects/${encodeURIComponent(projectId)}/group-grants`;

/** The roles a project offers its groups, loaded once per project. */
function useProjectRoleOptions(projectIds: string[]) {
  const [options, setOptions] = useState<Record<string, RoleOption[]>>({});
  const key = [...new Set(projectIds)].sort().join(",");
  useEffect(() => {
    let live = true;
    const missing = key.split(",").filter((id) => id && !(id in options));
    for (const projectId of missing) {
      void apiFetch<ProjectGrantOptions>(roleOptionsPath(projectId))
        .then((result) => {
          if (live)
            setOptions((current) => ({
              ...current,
              [projectId]: result.role_options,
            }));
        })
        .catch(() => {
          if (live) setOptions((current) => ({ ...current, [projectId]: [] }));
        });
    }
    return () => {
      live = false;
    };
    // options is read only to skip projects already loaded.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return options;
}

/** Grant, change and revoke one group's project access in one place. */
export function GroupProjectAccess({
  group,
  grants,
  loading,
  canManage,
  onChanged,
  onError,
}: {
  group: Group;
  grants: GroupProjectGrant[];
  loading: boolean;
  canManage: boolean;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const { t } = useI18n();
  const confirm = useConfirm();
  // The caller's own capabilities per project come from /projects, which an
  // administrator's project registry (/admin/projects) does not include.
  const [projects, setProjects] = useState<ProjectOption[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    apiFetch<ProjectOption[]>("/projects", { signal: controller.signal })
      .then(setProjects)
      .catch((cause) => {
        if (!controller.signal.aborted)
          onError(
            cause instanceof Error
              ? cause.message
              : defineSourceText("Failed to load projects"),
          );
      });
    return () => controller.abort();
  }, [onError]);
  const [projectId, setProjectId] = useState("");
  const [roleId, setRoleId] = useState("");
  const [busy, setBusy] = useState(false);

  // A group can only be granted projects in its own organization, and only
  // by someone allowed to grant groups there.
  const grantable = useMemo(
    () =>
      projects
        .filter(
          (project) =>
            group.tenant_id !== null &&
            project.tenant_id === group.tenant_id &&
            project.effective_capabilities.includes("project.group.grant") &&
            !grants.some((grant) => grant.project_id === project.id),
        )
        .sort((a, b) => a.name.localeCompare(b.name)),
    [grants, group.tenant_id, projects],
  );
  const roleOptions = useProjectRoleOptions([
    ...grants.filter((grant) => grant.can_manage).map((g) => g.project_id),
    ...(projectId ? [projectId] : []),
  ]);
  const newRoles = projectId ? roleOptions[projectId] : undefined;

  useEffect(() => {
    setProjectId("");
    setRoleId("");
  }, [group.id]);

  const grant = async (targetProject: string, targetRole: string) => {
    setBusy(true);
    try {
      await apiFetch(roleOptionsPath(targetProject), {
        method: "POST",
        body: JSON.stringify({ group_id: group.id, role_id: targetRole }),
      });
      await onChanged();
      toast.success(t("Project access updated"));
      return true;
    } catch (cause) {
      onError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Update failed"),
      );
      return false;
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (target: GroupProjectGrant) => {
    const projectName = target.project_name ?? t("this project");
    if (
      !(await confirm({
        title: defineText('Revoke "{value0}" from {value1}?', {
          value0: group.name,
          value1: projectName,
        }),
        description: t(
          "Users keep any direct project memberships or access inherited through other groups.",
        ),
        confirmLabel: t("Revoke"),
      }))
    ) {
      return;
    }
    setBusy(true);
    try {
      await apiFetch(
        `${roleOptionsPath(target.project_id)}/${encodeURIComponent(group.id)}`,
        { method: "DELETE" },
      );
      await onChanged();
      toast.success(t("Project access revoked"));
    } catch (cause) {
      onError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Revoke failed"),
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      {canManage && group.tenant_id !== null && (
        <div className="space-y-2 rounded border border-border p-2">
          <select
            aria-label={t("Project")}
            className={`${nativeSelectCls} w-full`}
            value={projectId}
            disabled={busy}
            onChange={(event) => {
              setProjectId(event.target.value);
              setRoleId("");
            }}
          >
            <option value="">
              {grantable.length
                ? t("Choose a project")
                : t("No other projects you can grant")}
            </option>
            {grantable.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
          <div className="flex min-w-0 gap-2">
            <select
              aria-label={t("Role")}
              className={cn(nativeSelectCls, "min-w-0 flex-1")}
              value={roleId}
              disabled={busy || !projectId || !newRoles}
              onChange={(event) => setRoleId(event.target.value)}
            >
              <option value="">
                {projectId && !newRoles ? t("Loading…") : t("Role")}
              </option>
              {(newRoles ?? []).map((role) => (
                <option key={role.id} value={role.id}>
                  {role.name}
                </option>
              ))}
            </select>
            <Button
              size="sm"
              disabled={busy || !projectId || !roleId}
              onClick={() =>
                void grant(projectId, roleId).then((done) => {
                  if (done) {
                    setProjectId("");
                    setRoleId("");
                  }
                })
              }
            >
              {t("Add")}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {t(
              "Everyone in the group gets this role in the project, now and when they join later.",
            )}
          </p>
        </div>
      )}

      {loading && grants.length === 0 ? (
        <div className="text-xs text-muted-foreground">
          {t("Loading project access...")}
        </div>
      ) : grants.length === 0 ? (
        <div className="rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
          {t("This group has not been granted access to any projects.")}
        </div>
      ) : (
        <ul className="divide-y divide-border rounded border border-border">
          {grants.map((row) => {
            const options = roleOptions[row.project_id];
            return (
              <li key={row.id} className="flex items-start gap-3 px-3 py-2">
                <IconFolderCheck
                  size={16}
                  className="mt-0.5 shrink-0 text-muted-foreground"
                />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">
                    {row.project_name ?? t("Unknown project")}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {t("Granted {value0}", {
                      value0: formatTimestamp(row.added_at),
                    })}
                  </div>
                </div>
                {row.can_manage && options ? (
                  <>
                    <select
                      className={cn(
                        nativeSelectCls,
                        "w-28 shrink-0 py-1 text-xs",
                      )}
                      value={row.role_id}
                      disabled={busy}
                      onChange={(event) =>
                        void grant(row.project_id, event.target.value)
                      }
                      aria-label={t("Change {value0} access", {
                        value0: row.project_name ?? t("project"),
                      })}
                    >
                      {!options.some((role) => role.id === row.role_id) && (
                        <option value={row.role_id}>
                          {row.role_name ?? row.role}
                        </option>
                      )}
                      {options.map((role) => (
                        <option key={role.id} value={role.id}>
                          {role.name}
                        </option>
                      ))}
                    </select>
                    <ActionTooltip
                      label={defineSourceText("Revoke project access")}
                    >
                      <Button
                        size="icon"
                        variant="ghost"
                        disabled={busy}
                        onClick={() => void revoke(row)}
                        aria-label={t("Revoke {value0} access", {
                          value0: row.project_name ?? t("project"),
                        })}
                      >
                        <IconTrash size={14} />
                      </Button>
                    </ActionTooltip>
                  </>
                ) : (
                  <span className="text-xs text-muted-foreground">
                    {row.role_name ?? row.role}
                  </span>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
