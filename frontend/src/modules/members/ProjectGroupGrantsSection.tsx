import { IconPlus, IconTrash, IconUsersGroup } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { ApiRequestError, apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { nativeSelectCls } from "@/modules/custom-fields/styles";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

/** Mirrors backend/api/groups/schemas.py:ProjectGroupGrantOut. */
interface ProjectGroupGrant {
  id: string;
  group_id: string;
  group_name: string | null;
  role: string;
  role_id: string;
  role_name: string;
  added_by: string | null;
  added_at: string;
}

interface ProjectGroupGrantListResponse {
  grants: ProjectGroupGrant[];
  roles: string[];
  role_options: RoleOption[];
}

interface RoleOption {
  id: string;
  name: string;
  builtin: boolean;
}

/** Mirrors backend/api/groups/schemas.py:GroupOut — only the fields we render. */
interface GroupOption {
  id: string;
  name: string;
}

interface Props {
  projectId: string;
}

/** Per-project group-grants section. Lives below the members table on
 * the project members page. Listing requires project-admin (404
 * otherwise — same anti-enumeration shape as the members endpoint),
 * so non-admin members never see the section.
 *
 * Group dropdown comes from /api/groups which is system-admin only.
 * Project-admins-without-system-admin will see the section but the
 * dropdown stays empty; the empty-state copy explains they need to
 * ask an admin to create a group first. */
export function ProjectGroupGrantsSection({ projectId }: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [grants, setGrants] = useState<ProjectGroupGrant[]>([]);
  const [roles, setRoles] = useState<RoleOption[]>([]);
  const [loadState, setLoadState] = useState<
    "loading" | "ready" | "forbidden" | "error"
  >("loading");
  const [error, setError] = useState<string | null>(null);
  const [showAdd, setShowAdd] = useState(false);
  const [allGroups, setAllGroups] = useState<GroupOption[]>([]);
  const [allGroupsAvailable, setAllGroupsAvailable] = useState(true);
  const [pickedGroup, setPickedGroup] = useState<string>("");
  const [pickedRole, setPickedRole] = useState<string>("");

  const refresh = useCallback(async () => {
    try {
      setError(null);
      const res = await apiFetch<ProjectGroupGrantListResponse>(
        `/projects/${projectId}/group-grants`,
      );
      setGrants(res.grants);
      setRoles(res.role_options);
      setPickedRole((current) => current || res.role_options[0]?.id || "");
      setLoadState("ready");
    } catch (e) {
      // 404 from verify_project_role means "not project-admin" — hide
      // the section silently so non-admins on the members page don't
      // see an angry red banner.
      if (e instanceof ApiRequestError && e.status === 404) {
        setLoadState("forbidden");
        return;
      }
      setError(e instanceof Error ? e.message : defineSourceText("Failed to load"));
      setLoadState("error");
    }
  }, [projectId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Load the global group list when the user opens the add form.
  // /api/groups requires system-admin so a project-admin who isn't
  // a system admin gets a 403 here — handle gracefully. We
  // deliberately don't depend on ``pickedGroup``: the effect should
  // fire once per form-open, not on every dropdown change.
  useEffect(() => {
    if (!showAdd) return;
    let cancelled = false;
    void (async () => {
      try {
        const data = await apiFetch<GroupOption[]>("/groups");
        if (!cancelled) {
          setAllGroups(data);
          setAllGroupsAvailable(true);
          // Functional setState to seed only when nothing is picked
          // yet, without re-running the effect when ``pickedGroup``
          // changes from user interaction.
          setPickedGroup((prev) => prev || data[0]?.id || "");
        }
      } catch (e) {
        if (cancelled) return;
        if (
          e instanceof ApiRequestError &&
          (e.status === 403 || e.status === 404)
        ) {
          setAllGroupsAvailable(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [showAdd]);

  const submitGrant = async () => {
    if (!pickedGroup) {
      setError(defineSourceText("Pick a group"));
      return;
    }
    setError(null);
    try {
      await apiFetch(`/projects/${projectId}/group-grants`, {
        method: "POST",
        body: JSON.stringify({ group_id: pickedGroup, role_id: pickedRole }),
      });
      toast.success(i18nT("Group role granted"));
      setShowAdd(false);
      setPickedGroup("");
      void refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Grant failed"));
    }
  };

  const onRoleChange = async (grant: ProjectGroupGrant, nextRole: string) => {
    if (nextRole === grant.role_id) return;
    try {
      await apiFetch(`/projects/${projectId}/group-grants`, {
        method: "POST",
        body: JSON.stringify({ group_id: grant.group_id, role_id: nextRole }),
      });
      void refresh();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Failed to update role"),
      );
    }
  };

  const onRevoke = async (grant: ProjectGroupGrant) => {
    const label = grant.group_name ?? grant.group_id;
    if (
      !(await confirm({
        title: defineText('Revoke "{value0}" access?', { value0: label }),
        description: i18nT(
          "Users in this group lose any access they inherited via this grant. Direct project memberships are unaffected.",
        ),
        confirmLabel: i18nT("Revoke"),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/projects/${projectId}/group-grants/${grant.group_id}`, {
        method: "DELETE",
      });
      toast.success(i18nT("Grant revoked"));
      void refresh();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Revoke failed"));
    }
  };

  if (loadState === "forbidden") {
    return null;
  }

  return (
    <section className="mt-6">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="flex items-center gap-2 text-base font-semibold">
          <IconUsersGroup className="h-4 w-4 text-muted-foreground" />
          {i18nRich("Group access")}
        </h2>
        <Button
          size="sm"
          variant="outline"
          onClick={() => setShowAdd((v) => !v)}
          disabled={loadState !== "ready"}
        >
          <IconPlus className="mr-1 h-3.5 w-3.5" />
          {i18nRich("Grant a group")}
        </Button>
      </div>

      {error && (
        <div className="mb-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {showAdd && (
        <div className="mb-3 rounded border border-border bg-card p-3">
          {allGroupsAvailable ? (
            allGroups.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                {i18nRich(
                  "No groups exist yet. An org admin needs to create one under <tag0>{value0}</tag0>.",
                  {
                    value0: "/admin/groups",
                    tag0: (chunks) => <code>{chunks}</code>,
                  },
                )}
              </p>
            ) : (
              <div className="grid gap-2">
                <label className="flex flex-col gap-1 text-xs">
                  <span className="text-muted-foreground">
                    {i18nT("Group")}
                  </span>
                  <select
                    className={nativeSelectCls}
                    value={pickedGroup}
                    onChange={(e) => setPickedGroup(e.target.value)}
                  >
                    {allGroups.map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex flex-col gap-1 text-xs">
                  <span className="text-muted-foreground">{i18nT("Role")}</span>
                  <select
                    className={nativeSelectCls}
                    value={pickedRole}
                    onChange={(e) => setPickedRole(e.target.value)}
                  >
                    {roles.map((role) => (
                      <option key={role.id} value={role.id}>
                        {role.name}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="flex justify-end gap-2 pt-1">
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setShowAdd(false);
                      setPickedGroup("");
                    }}
                  >
                    {i18nT("Cancel")}
                  </Button>
                  <Button
                    size="sm"
                    onClick={submitGrant}
                    disabled={!pickedRole}
                  >
                    {i18nT("Grant")}
                  </Button>
                </div>
              </div>
            )
          ) : (
            <p className="text-xs text-muted-foreground">
              {i18nT(
                "You can grant existing groups but can&apos;t list them — that needs a system admin. Ask an admin to add the group, then come back here.",
              )}
            </p>
          )}
        </div>
      )}

      {loadState === "loading" && (
        <div className="text-xs text-muted-foreground">{i18nT("Loading…")}</div>
      )}
      {loadState === "ready" && grants.length === 0 && !showAdd && (
        <div className="rounded border border-border bg-muted/20 px-3 py-2 text-xs text-muted-foreground">
          {i18nT(
            "No groups have been granted access to this project. Direct project members above are still authoritative.",
          )}
        </div>
      )}
      {grants.length > 0 && (
        <div className="rounded-md border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/30 text-left text-xs uppercase tracking-wide text-muted-foreground">
              <tr>
                <th className="px-4 py-2 font-medium">{i18nT("Group")}</th>
                <th className="px-4 py-2 font-medium">{i18nT("Role")}</th>
                <th className="px-4 py-2 font-medium">{i18nT("Granted")}</th>
                <th className="w-16" />
              </tr>
            </thead>
            <tbody>
              {grants.map((g) => (
                <tr key={g.id} className="border-t border-border">
                  <td className="px-4 py-2 font-medium">
                    {g.group_name ?? g.group_id}
                  </td>
                  <td className="px-4 py-2">
                    <select
                      className={nativeSelectCls}
                      value={g.role_id}
                      onChange={(e) => onRoleChange(g, e.target.value)}
                    >
                      {roles.map((role) => (
                        <option key={role.id} value={role.id}>
                          {role.name}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="px-4 py-2 text-xs text-muted-foreground">
                    {new Date(g.added_at).toLocaleDateString(getActiveLocale())}
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="icon"
                      variant="ghost"
                      onClick={() => onRevoke(g)}
                      aria-label={i18nT("Revoke {value0}", {
                        value0: g.group_name ?? g.group_id,
                      })}
                    >
                      <IconTrash size={14} />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
