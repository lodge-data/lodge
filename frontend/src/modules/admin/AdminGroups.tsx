import {
  IconPlus,
  IconRefresh,
  IconTrash,
  IconUserPlus,
  IconUsersGroup,
} from "@tabler/icons-react";
import type { FormEvent } from "react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { ApiRequestError, apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  ActionTooltip,
  CreateGroupDialog,
  GroupIdentityCell,
  GroupMetric,
  GroupMembersList,
} from "./AdminGroupsComponents";
import { GroupMemberInvite } from "./GroupMemberInvite";
import { GroupProjectAccess } from "./GroupProjectAccess";
import { UnassignedGroups } from "./UnassignedGroups";
import {
  defineSourceText,
  defineText,
  useI18n,
  getActiveLocale,
} from "@/lib/i18n";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";

export interface Group {
  id: string;
  /** The organization the group belongs to; null only for legacy groups. */
  tenant_id: string | null;
  name: string;
  description: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
  member_count: number;
  project_grant_count: number;
}

export interface GroupMember {
  id: string;
  user_id: string;
  email: string | null;
  display_name: string | null;
  added_by: string | null;
  added_at: string;
}

export interface GroupProjectGrant {
  id: string;
  project_id: string;
  project_name: string | null;
  role: string;
  role_id: string;
  role_name: string | null;
  added_by: string | null;
  added_at: string;
  /** Whether the caller may change or revoke this grant (tenant.user.manage
   * plus project.group.grant on the project). */
  can_manage: boolean;
}

export interface UserLookupRow {
  id: string;
  email: string;
  display_name: string | null;
  tenant_id: string | null;
}

interface AdminUsersResponse {
  users: UserLookupRow[];
}

interface SortState {
  key: string;
  direction: DataTableSortDirection;
}

export function AdminGroups() {
  const { t: i18nT } = useI18n();
  // Listing takes tenant.user.read (the page's rule); every change to a
  // group or its membership takes tenant.user.manage.
  const { can } = useAdminCan();
  const canManageGroups = can("tenant.user.manage");
  const confirm = useConfirm();
  const [groups, setGroups] = useState<Group[]>([]);
  const [members, setMembers] = useState<GroupMember[]>([]);
  const [grants, setGrants] = useState<GroupProjectGrant[]>([]);
  const [loading, setLoading] = useState(false);
  const [detailsLoading, setDetailsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortState>({
    key: "name",
    direction: "asc",
  });
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [userSearch, setUserSearch] = useState("");
  const [userMatches, setUserMatches] = useState<UserLookupRow[]>([]);
  const [unassigned, setUnassigned] = useState<Group[]>([]);
  // A system administrator has no organization of their own: the page works
  // on one at a time, starting with the current project's.
  const { activeProject } = useActiveProject();
  const { tenants, tenantId, setTenantId } = useAdminTenantTarget(
    activeProject?.tenant_id ?? null,
  );
  const isSystemAdmin = useIsSystemAdmin();
  // A system administrator works in one organization at a time; until the
  // organization list has loaded there is nothing to read.
  const organizationReady = !isSystemAdmin || Boolean(tenantId);
  const tenantHeaders = useMemo(
    () => (tenantId ? { "X-Tenant-Id": tenantId } : undefined),
    [tenantId],
  );

  const selectedGroup = useMemo(
    () => groups.find((group) => group.id === selectedId) ?? null,
    [groups, selectedId],
  );
  const groupTenant = selectedGroup?.tenant_id ?? null;

  const loadGroups = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [data, orphans] = await Promise.all([
        apiFetch<Group[]>("/groups", { headers: tenantHeaders }),
        isSystemAdmin
          ? apiFetch<Group[]>("/groups?unassigned=true")
          : Promise.resolve([]),
      ]);
      setGroups(data);
      setUnassigned(orphans);
      setSelectedId((current) =>
        current && data.some((group) => group.id === current)
          ? current
          : (data[0]?.id ?? null),
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load groups"),
      );
    } finally {
      setLoading(false);
    }
  }, [isSystemAdmin, tenantHeaders]);

  const loadDetails = useCallback(
    async (groupId: string) => {
      setDetailsLoading(true);
      setError(null);
      try {
        const [memberRows, grantRows] = await Promise.all([
          apiFetch<GroupMember[]>(`/groups/${groupId}/members`, {
            headers: tenantHeaders,
          }),
          apiFetch<GroupProjectGrant[]>(`/groups/${groupId}/project-grants`, {
            headers: tenantHeaders,
          }),
        ]);
        setMembers(memberRows);
        setGrants(grantRows);
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : defineSourceText("Failed to load group details"),
        );
        setMembers([]);
        setGrants([]);
      } finally {
        setDetailsLoading(false);
      }
    },
    [tenantHeaders],
  );

  useEffect(() => {
    if (organizationReady) void loadGroups();
  }, [loadGroups, organizationReady]);

  useEffect(() => {
    if (selectedId) {
      void loadDetails(selectedId);
      return;
    }
    setMembers([]);
    setGrants([]);
  }, [loadDetails, selectedId]);

  useEffect(() => {
    const trimmed = userSearch.trim();
    if (!trimmed) {
      setUserMatches([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          // Only people in the group's organization can join it.
          const res = await apiFetch<AdminUsersResponse>(
            `/admin/users?search=${encodeURIComponent(trimmed)}&limit=8`,
            groupTenant ? { headers: { "X-Tenant-Id": groupTenant } } : {},
          );
          if (!cancelled)
            setUserMatches(
              res.users.filter((user) => user.tenant_id === groupTenant),
            );
        } catch {
          if (!cancelled) setUserMatches([]);
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [groupTenant, userSearch]);

  const visibleGroups = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const filtered = needle
      ? groups.filter((group) =>
          `${group.name} ${group.description ?? ""}`
            .toLowerCase()
            .includes(needle),
        )
      : groups;
    return [...filtered].sort((a, b) => compareGroups(a, b, sort));
  }, [groups, search, sort]);

  const columns = useMemo<DataTableColumn<Group>[]>(
    () => [
      {
        key: "name",
        header: defineSourceText("Group"),
        sortable: true,
        cell: (group) => (
          <button
            type="button"
            onClick={() => setSelectedId(group.id)}
            className="block max-w-sm text-left"
          >
            <GroupIdentityCell
              group={group}
              selected={group.id === selectedId}
            />
          </button>
        ),
      },
      {
        key: "member_count",
        header: defineSourceText("Members"),
        align: "right",
        sortable: true,
        cell: (group) => group.member_count.toLocaleString(getActiveLocale()),
      },
      {
        key: "project_grant_count",
        header: defineSourceText("Project access"),
        align: "right",
        sortable: true,
        cell: (group) =>
          group.project_grant_count.toLocaleString(getActiveLocale()),
      },
      {
        key: "updated_at",
        header: defineSourceText("Updated"),
        sortable: true,
        cell: (group) =>
          new Date(group.updated_at).toLocaleDateString(getActiveLocale()),
      },
    ],
    [selectedId],
  );

  const createGroup = async (event: FormEvent) => {
    event.preventDefault();
    if (!newName.trim()) return;
    setCreating(true);
    setError(null);
    try {
      await apiFetch("/groups", {
        method: "POST",
        headers: tenantHeaders,
        body: JSON.stringify({
          name: newName.trim(),
          description: newDescription.trim() || null,
          ...(isSystemAdmin && tenantId ? { tenant_id: tenantId } : {}),
        }),
      });
      setCreateOpen(false);
      setNewName("");
      setNewDescription("");
      await loadGroups();
      toast.success(i18nT("Group created"));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Create failed"),
      );
    } finally {
      setCreating(false);
    }
  };

  const deleteGroup = async (group: Group) => {
    const blastRadius = [
      defineSourceText("{count, plural, one {# member} other {# members}}", {
        count: group.member_count,
      }),
      defineSourceText(
        "{count, plural, one {# project access grant} other {# project access grants}}",
        { count: group.project_grant_count },
      ),
    ].join(" and ");
    if (
      !(await confirm({
        title: defineText('Delete "{value0}"?', { value0: group.name }),
        description: defineText(
          "This removes {value0}. Users keep direct project memberships.",
          { value0: blastRadius },
        ),
        confirmLabel: i18nT("Delete"),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/groups/${group.id}`, { method: "DELETE" });
      if (selectedId === group.id) setSelectedId(null);
      await loadGroups();
      toast.success(i18nT("Group deleted"));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Delete failed"),
      );
    }
  };

  const addMember = async (userId: string) => {
    if (!selectedId) return;
    setError(null);
    try {
      await apiFetch(`/groups/${selectedId}/members`, {
        method: "POST",
        body: JSON.stringify({ user_id: userId }),
      });
      setUserSearch("");
      setUserMatches([]);
      await Promise.all([loadGroups(), loadDetails(selectedId)]);
      toast.success(i18nT("Member added"));
    } catch (err) {
      setError(
        err instanceof ApiRequestError
          ? err.message
          : defineSourceText("Add failed"),
      );
    }
  };

  const removeMember = async (member: GroupMember) => {
    if (!selectedId || !selectedGroup) return;
    const label =
      member.display_name ?? member.email ?? defineSourceText("this user");
    if (
      !(await confirm({
        title: defineText("Remove {value0}?", { value0: label }),
        description: defineText(
          'They lose access inherited from "{value0}". Direct project memberships are unchanged.',
          { value0: selectedGroup.name },
        ),
        confirmLabel: i18nT("Remove"),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/groups/${selectedId}/members/${member.user_id}`, {
        method: "DELETE",
      });
      await Promise.all([loadGroups(), loadDetails(selectedId)]);
      toast.success(i18nT("Member removed"));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Remove failed"),
      );
    }
  };

  const totals = useMemo(
    () => ({
      groups: groups.length,
      members: groups.reduce((sum, group) => sum + group.member_count, 0),
      grants: groups.reduce((sum, group) => sum + group.project_grant_count, 0),
    }),
    [groups],
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between px-2 pb-2 pt-2">
        <div className="flex items-center gap-3">
          <IconUsersGroup className="h-5 w-5 text-muted-foreground" />
          <h1 className="text-lg font-semibold text-foreground">
            {i18nT("Groups")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          {isSystemAdmin && (
            <select
              aria-label={i18nT("Organization")}
              value={tenantId}
              className="h-8 max-w-52 rounded border bg-background px-2 text-xs"
              onChange={(event) => {
                setTenantId(event.target.value);
                setSelectedId(null);
              }}
            >
              {tenants.map((tenant) => (
                <option key={tenant.id} value={tenant.id}>
                  {tenant.name}
                </option>
              ))}
            </select>
          )}
          <ActionTooltip label={defineSourceText("Refresh")}>
            <Button
              size="icon"
              variant="outline"
              onClick={loadGroups}
              disabled={loading}
            >
              <IconRefresh
                size={16}
                className={loading ? "animate-spin" : ""}
              />
            </Button>
          </ActionTooltip>
          {canManageGroups && (
            <Button size="sm" onClick={() => setCreateOpen(true)}>
              <IconPlus size={15} />
              {i18nT("Add group")}
            </Button>
          )}
        </div>
      </div>
      <Separator />

      {error && (
        <div className="m-3 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive">
          {error}
        </div>
      )}

      {canManageGroups && unassigned.length > 0 && tenantId && (
        <UnassignedGroups
          groups={unassigned}
          tenantName={
            tenants.find((tenant) => tenant.id === tenantId)?.name ?? ""
          }
          tenantId={tenantId}
          onMoved={loadGroups}
          onError={setError}
        />
      )}

      <div className="grid gap-3 p-3 md:grid-cols-3">
        <GroupMetric label={defineSourceText("Groups")} value={totals.groups} />
        <GroupMetric
          label={defineSourceText("Total memberships")}
          value={totals.members}
        />
        <GroupMetric
          label={defineSourceText("Project access grants")}
          value={totals.grants}
        />
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 gap-3 px-3 pb-3 xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="min-h-0 overflow-hidden rounded border border-border bg-card">
          <DataTable
            columns={columns}
            rows={visibleGroups}
            rowKey={(group) => group.id}
            loading={loading}
            search={{
              value: search,
              onChange: setSearch,
              placeholder: i18nT("Search groups..."),
            }}
            sort={{ value: sort, onChange: setSort }}
            emptyState="No groups match this view."
            rowActions={
              canManageGroups
                ? (group) => (
                    <ActionTooltip label={defineSourceText("Delete group")}>
                      <Button
                        size="icon"
                        variant="ghost"
                        onClick={() => deleteGroup(group)}
                        aria-label={i18nT("Delete {value0}", {
                          value0: group.name,
                        })}
                      >
                        <IconTrash size={15} />
                      </Button>
                    </ActionTooltip>
                  )
                : undefined
            }
          />
        </div>

        <aside className="min-h-0 overflow-hidden rounded border border-border bg-card">
          {selectedGroup ? (
            <div className="flex h-full flex-col">
              <div className="border-b border-border px-3 py-3">
                <div className="truncate text-sm font-semibold">
                  {selectedGroup.name}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {selectedGroup.description || i18nT("No description")}
                </div>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <section className="border-b border-border p-3">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <h2 className="text-xs font-semibold text-muted-foreground">
                      {i18nT("Members")}
                    </h2>
                    <IconUserPlus size={14} className="text-muted-foreground" />
                  </div>
                  <GroupMembersList
                    loading={detailsLoading}
                    members={members}
                    search={userSearch}
                    searchMatches={userMatches}
                    onSearchChange={setUserSearch}
                    onAddMember={canManageGroups ? addMember : undefined}
                    onRemoveMember={canManageGroups ? removeMember : undefined}
                  />
                  {canManageGroups && (
                    <GroupMemberInvite
                      key={selectedGroup.id}
                      email={userSearch}
                      hasAccount={userMatches.some(
                        (user) =>
                          user.email.toLowerCase() ===
                          userSearch.trim().toLowerCase(),
                      )}
                      group={selectedGroup}
                      isSystemAdmin={isSystemAdmin}
                      onInvited={async () => {
                        setUserSearch("");
                        setUserMatches([]);
                        await Promise.all([
                          loadGroups(),
                          loadDetails(selectedGroup.id),
                        ]);
                      }}
                      onError={setError}
                    />
                  )}
                </section>
                <section className="p-3">
                  <h2 className="mb-2 text-xs font-semibold text-muted-foreground">
                    {i18nT("Project access")}
                  </h2>
                  <GroupProjectAccess
                    group={selectedGroup}
                    grants={grants}
                    loading={detailsLoading}
                    canManage={canManageGroups}
                    onChanged={async () => {
                      await Promise.all([
                        loadGroups(),
                        loadDetails(selectedGroup.id),
                      ]);
                    }}
                    onError={setError}
                  />
                </section>
              </div>
            </div>
          ) : (
            <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
              {i18nT(
                "Select a group to manage its members and project access.",
              )}
            </div>
          )}
        </aside>
      </div>

      <CreateGroupDialog
        open={createOpen}
        creating={creating}
        name={newName}
        description={newDescription}
        onNameChange={setNewName}
        onDescriptionChange={setNewDescription}
        onClose={() => {
          setCreateOpen(false);
          setNewName("");
          setNewDescription("");
        }}
        onSubmit={createGroup}
      />
    </div>
  );
}

function compareGroups(a: Group, b: Group, sort: SortState): number {
  const direction = sort.direction === "asc" ? 1 : -1;
  const value = (group: Group) => {
    switch (sort.key) {
      case "member_count":
        return group.member_count;
      case "project_grant_count":
        return group.project_grant_count;
      case "updated_at":
        return new Date(group.updated_at).getTime();
      default:
        return group.name.toLowerCase();
    }
  };
  const left = value(a);
  const right = value(b);
  if (left < right) return -1 * direction;
  if (left > right) return direction;
  return a.name.localeCompare(b.name);
}
