import { IconCrown, IconPlus, IconTrash, IconUsers } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import {
  listMembers,
  removeMember,
  setMemberRole,
  type ProjectMember,
  type ProjectMemberList,
} from "@/modules/members/api";
import { AddMemberDialog } from "@/modules/members/AddMemberDialog";
import { extractErrorMessage } from "@/api/response";
import { ProjectAppSourceRequestsSection } from "@/modules/members/ProjectAppSourceRequestsSection";
import { ProjectGroupGrantsSection } from "@/modules/members/ProjectGroupGrantsSection";
import { ProjectGuestsSection } from "@/modules/members/ProjectGuestsSection";
import { useConfirm } from "@/providers/ConfirmProvider";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";

export function ProjectMembersPage() {
  const { t: i18nT } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const [data, setData] = useState<ProjectMemberList | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [addOpen, setAddOpen] = useState(false);
  const confirm = useConfirm();
  const entitlements = useProjectEntitlements(projectId);
  const canManageMembers = entitlements.has("project.member.manage");
  const resolvingProjectRole = entitlements.loading;
  const projectTenantId =
    useActiveProject().projects.find((p) => p.id === projectId)?.tenant_id ??
    null;
  const memberEmails = useMemo(
    () =>
      new Set(
        (data?.members ?? []).flatMap((m) =>
          m.email ? [m.email.toLowerCase()] : [],
        ),
      ),
    [data],
  );

  const refresh = useCallback(async () => {
    if (!projectId || !canManageMembers) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await listMembers(projectId);
      setData(res);
    } catch (e) {
      setErr(extractErrorMessage(e, "Unable to load members"));
    } finally {
      setLoading(false);
    }
  }, [canManageMembers, projectId]);

  useEffect(() => {
    if (resolvingProjectRole) return;
    if (!canManageMembers) {
      setLoading(false);
      setData(null);
      setErr(null);
      return;
    }
    void refresh();
  }, [canManageMembers, refresh, resolvingProjectRole]);

  const onRoleChange = useCallback(
    async (m: ProjectMember, newRoleId: string) => {
      if (!projectId || m.is_owner || m.role_id === newRoleId) return;
      try {
        await setMemberRole(projectId, m.user_id, newRoleId);
        toast.success(
          i18nT("Updated {value0}'s role", {
            value0: m.email ?? m.user_id,
          }),
        );
        refresh();
      } catch (e) {
        toast.error(extractErrorMessage(e, "Failed to change role"));
      }
    },
    [i18nT, projectId, refresh],
  );

  const onRemove = useCallback(
    async (m: ProjectMember) => {
      if (!projectId || m.is_owner) return;
      const label = m.email ?? m.user_id;
      const ok = await confirm({
        title: i18nT("Remove member?"),
        description: defineText("{value0} will lose access to this project.", {
          value0: label,
        }),
        confirmLabel: i18nT("Remove"),
        variant: "destructive",
      });
      if (!ok) return;
      try {
        await removeMember(projectId, m.user_id);
        toast.success(i18nT("Removed {value0}", { value0: label }));
        refresh();
      } catch (e) {
        toast.error(extractErrorMessage(e, "Failed to remove member"));
      }
    },
    [projectId, confirm, i18nT, refresh],
  );

  if (!projectId) return null;
  if (!resolvingProjectRole && !canManageMembers) {
    return (
      <div className="flex h-full flex-col overflow-hidden">
        <header className="flex items-center gap-2 border-b border-border px-4 py-3 sm:px-6 sm:py-4">
          <IconUsers size={20} className="text-muted-foreground" />
          <h1 className="text-lg font-semibold">{i18nT("Project members")}</h1>
        </header>
        <div className="flex flex-1 items-center justify-center p-6">
          <div className="max-w-md rounded-md border border-border bg-card p-5 text-center">
            <div className="font-medium">
              {i18nT("Member management is not available.")}
            </div>
            <p className="mt-2 text-sm text-muted-foreground">
              {i18nT(
                "Your role does not include permission to change membership and group access.",
              )}
            </p>
            <Button asChild className="mt-4" variant="outline">
              <Link to={`/projects/${projectId}/workspace`}>
                {i18nT("Back to workspace")}
              </Link>
            </Button>
          </div>
        </div>
      </div>
    );
  }
  const roles = data?.role_options ?? [];

  return (
    <div className="flex h-full flex-col overflow-hidden">
      <header className="flex items-center justify-between gap-4 border-b border-border px-4 py-3 sm:px-6 sm:py-4">
        <div className="flex items-center gap-2">
          <IconUsers size={20} className="text-muted-foreground" />
          <h1 className="text-lg font-semibold">{i18nT("Project members")}</h1>
        </div>
        <Button size="sm" onClick={() => setAddOpen(true)}>
          <IconPlus size={14} className="mr-1" /> {i18nT("Add member")}
        </Button>
      </header>
      <div className="flex-1 overflow-y-auto p-4 sm:p-6">
        {err && (
          <div className="mb-4 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive">
            {err}
          </div>
        )}
        {loading && !data && (
          <div className="text-sm text-muted-foreground">
            {i18nT("Loading…")}
          </div>
        )}
        {data && (
          <>
            <div className="rounded-md border border-border">
              <table className="w-full text-sm">
                <thead className="bg-muted/30">
                  <tr className="text-left">
                    <th className="px-4 py-2 font-medium">{i18nT("User")}</th>
                    <th className="px-4 py-2 font-medium">{i18nT("Role")}</th>
                    <th className="px-4 py-2 font-medium">{i18nT("Added")}</th>
                    <th className="w-16" />
                  </tr>
                </thead>
                <tbody>
                  {data.members.map((m) => (
                    <tr key={m.user_id} className="border-t border-border">
                      <td className="px-4 py-2">
                        <div className="flex items-center gap-2">
                          <div>
                            <div className="font-medium">
                              {m.display_name ?? m.email ?? m.user_id}
                            </div>
                            {m.email && m.display_name && (
                              <div className="text-xs text-muted-foreground">
                                {m.email}
                              </div>
                            )}
                          </div>
                          {m.is_owner && (
                            <Badge
                              variant="secondary"
                              className="flex items-center gap-1"
                            >
                              <IconCrown size={10} /> {i18nT("Owner")}
                            </Badge>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-2">
                        {m.is_owner ? (
                          <span className="text-muted-foreground">
                            {i18nT("admin")}
                          </span>
                        ) : (
                          <select
                            className={nativeSelectCls}
                            value={m.role_id ?? ""}
                            onChange={(e) => onRoleChange(m, e.target.value)}
                          >
                            {roles.map((role) => (
                              <option key={role.id} value={role.id}>
                                {role.name}
                              </option>
                            ))}
                          </select>
                        )}
                      </td>
                      <td className="px-4 py-2 text-muted-foreground">
                        {m.added_at
                          ? new Date(m.added_at).toLocaleDateString(
                              getActiveLocale(),
                            )
                          : "—"}
                      </td>
                      <td className="px-4 py-2 text-right">
                        {!m.is_owner && (
                          <Button
                            size="icon"
                            variant="ghost"
                            onClick={() => onRemove(m)}
                            aria-label={i18nT("Remove {value0}", {
                              value0: m.email ?? m.user_id,
                            })}
                          >
                            <IconTrash size={14} />
                          </Button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ProjectGroupGrantsSection projectId={projectId} />
            <ProjectGuestsSection
              projectId={projectId}
              tenantId={projectTenantId}
            />
            <ProjectAppSourceRequestsSection projectId={projectId} />
          </>
        )}
      </div>
      <AddMemberDialog
        open={addOpen}
        onClose={() => setAddOpen(false)}
        projectId={projectId}
        projectTenantId={projectTenantId}
        roles={roles}
        memberEmails={memberEmails}
        onMembersChanged={() => void refresh()}
      />
    </div>
  );
}
