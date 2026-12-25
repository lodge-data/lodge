import {
  IconRefresh,
  IconShieldCheck,
  IconUserPlus,
  IconUsers,
} from "@tabler/icons-react";
import {
  type FormEvent,
  useCallback,
  useEffect,
  useMemo,
  useState,
} from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import {
  DataTable,
  type DataTableColumn,
  type DataTableSortDirection,
} from "@/components/admin/DataTable";
import { Button } from "@/components/ui/button";
import { useAdminTenants } from "@/hooks/useAdminTenants";
import { useIsSystemAdmin } from "@/hooks/useIsSystemAdmin";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAuth } from "@/providers/AuthProvider";
import { useConfirm } from "@/providers/ConfirmProvider";
import {
  ActionTooltip,
  CreateUserDialog,
  SetupLinkBanner,
  StatusCell,
  UserCell,
  UserMetric,
  roleSortValue,
  statusSortValue,
} from "./UserManagementComponents";
import { AdminPageHeader } from "./adminUxControls";
import { setupLinkUrl, useCopySetupLink } from "./setupLink";
import type { ProjectSelections } from "./InviteProjects";
import type { SetupLinkState, User } from "./userManagementTypes";
import { UserRolesDialog, type UserTenantRole } from "./UserRolesDialog";
import { UserRowActions } from "./UserRowActions";
import { ChangeMemberEmailDialog } from "./ChangeMemberEmailDialog";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface PaginatedUsersResponse {
  users: User[];
  total: number;
  offset: number;
  limit: number;
  oidc_admin_groups_active: boolean;
  manageable_user_ids: string[];
  /** Each listed user's tenant-wide roles, direct and through a group. */
  tenant_roles: Record<string, UserTenantRole[]>;
}

interface SetupEmailOutcome {
  setup_email_sent: boolean;
  setup_email_error: string | null;
}

interface PasswordSetupLinkResponse extends SetupEmailOutcome {
  setup_path: string | null;
  expires_at: string;
}

interface UserCreateResponse extends User, SetupEmailOutcome {
  password_setup_path: string | null;
  password_setup_expires_at: string | null;
}

const PAGE_SIZE = 25;

export function UserManagement() {
  const { t: i18nT } = useI18n();
  const { user: currentUser, refresh: refreshAuth } = useAuth();
  const { can, canOpen, administrator } = useAdminCan();
  // Mirrors the backend: tenant.user.manage edits accounts, but only an
  // administrator may change admin status or act on an admin account.
  const canManageUsers = can("tenant.user.manage");
  const actorIsAdmin = administrator;
  const canChangeAdminStatus = canManageUsers && actorIsAdmin;
  // The backend answers per account (admin_authority_shortfall): a
  // non-administrator may not act on an account holding more than they do.
  const [manageableIds, setManageableIds] = useState<Set<string>>(new Set());
  const canActOn = (user: User) => manageableIds.has(user.id);
  const [tenantRoles, setTenantRoles] = useState<
    Record<string, UserTenantRole[]>
  >({});
  const [rolesUser, setRolesUser] = useState<User | null>(null);
  const [emailUser, setEmailUser] = useState<User | null>(null);
  const confirm = useConfirm();
  const copySetupLink = useCopySetupLink();
  const [users, setUsers] = useState<User[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<{
    key: string;
    direction: DataTableSortDirection;
  }>({ key: "email", direction: "asc" });
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [adminGroupsConfigured, setAdminGroupsConfigured] = useState(false);
  const [setupLink, setSetupLink] = useState<SetupLinkState | null>(null);
  const [newEmail, setNewEmail] = useState("");
  const [newDisplayName, setNewDisplayName] = useState("");
  const [newTenantId, setNewTenantId] = useState("");
  const [newProjects, setNewProjects] = useState<ProjectSelections>({});
  const [newGroups, setNewGroups] = useState<string[]>([]);

  // Tenant assignment is a system-admin surface: tenant-scoped admins
  // always operate inside their own tenant, so they never see it.
  const isSystemAdmin = useIsSystemAdmin();
  const { tenants } = useAdminTenants(isSystemAdmin);

  useEffect(() => {
    // Keep the invite dialog's controlled select in sync with the first
    // real option; invites always land in a tenant (system-scope users
    // are made by clearing the binding afterwards).
    if (tenants.length > 0) setNewTenantId((prev) => prev || tenants[0].id);
  }, [tenants]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      params.set("offset", String(offset));
      params.set("limit", String(PAGE_SIZE));
      if (search.trim()) params.set("search", search.trim());
      const data = await apiFetch<PaginatedUsersResponse>(
        `/admin/users?${params.toString()}`,
      );
      setUsers(data.users);
      setTotal(data.total);
      setAdminGroupsConfigured(data.oidc_admin_groups_active);
      setManageableIds(new Set(data.manageable_user_ids));
      setTenantRoles(data.tenant_roles);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : defineSourceText("Failed to load users"),
      );
    } finally {
      setLoading(false);
    }
  }, [offset, search]);

  const isAdminLockedForUser = (u: User): boolean =>
    adminGroupsConfigured && u.auth_provider === "oidc";

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    setOffset(0);
  }, [search]);

  const sortedUsers = useMemo(() => {
    return [...users].sort((a, b) => {
      const cmp = sortValue(a, sort.key).localeCompare(sortValue(b, sort.key));
      return sort.direction === "asc" ? cmp : -cmp;
    });
  }, [users, sort]);

  const active = users.filter((user) => user.is_active).length;
  const admins = users.filter((user) => user.is_admin && user.is_active).length;
  const pending = users.filter((user) => user.force_password_change).length;
  const inactive = users.filter((user) => !user.is_active).length;

  async function toggleAdmin(user: User) {
    const removing = user.is_admin;
    if (
      !(await confirm({
        title: defineText("{value0} admin privileges for {value1}?", {
          value0: removing ? "Remove" : "Grant",
          value1: user.email,
        }),
        confirmLabel: removing
          ? defineText("Remove admin")
          : defineText("Grant admin"),
        variant: removing ? "destructive" : "default",
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_admin: !user.is_admin }),
      });
      if (currentUser && user.id === currentUser.user_id) await refreshAuth();
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    }
  }

  async function setUserTenant(user: User, tenantId: string | null) {
    const tenantName = tenantId
      ? (tenants.find((t) => t.id === tenantId)?.name ?? "selected tenant")
      : "no tenant (deployment scope)";
    if (
      !(await confirm({
        title: defineText("Move {value0} to {value1}?", {
          value0: user.email,
          value1: tenantName,
        }),
        description: i18nT(
          "Tenant binding scopes what the user's admin actions and quotas apply to. Existing data keeps its current tenant.",
        ),
        confirmLabel: i18nT("Change tenant"),
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify({ tenant_id: tenantId }),
      });
      load();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Tenant change failed"),
      );
    }
  }

  async function toggleActive(user: User) {
    try {
      await apiFetch(`/admin/users/${user.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !user.is_active }),
      });
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Update failed"));
    }
  }

  async function revokeSessions(user: User) {
    if (
      !(await confirm({
        title: defineText("Sign out {value0} everywhere?", {
          value0: user.email,
        }),
        description: i18nT(
          "Every active session for this user is invalidated immediately.",
        ),
        confirmLabel: i18nT("Sign out everywhere"),
        variant: "destructive",
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/users/${user.id}/revoke-sessions`, {
        method: "POST",
      });
      toast.success(
        i18nT("Revoked all sessions for {value0}", { value0: user.email }),
      );
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Revoke failed"));
    }
  }

  /** Shared outcome handling for both invite paths: show the banner,
   * and either confirm the emailed invite or fall back to copying the
   * link (surfacing a send failure when there was one). */
  async function reportSetupLinkOutcome({
    email,
    path,
    expiresAt,
    outcome,
  }: {
    email: string;
    path: string | null;
    expiresAt: string;
    outcome: SetupEmailOutcome;
  }) {
    const url = path ? setupLinkUrl(path) : null;
    setSetupLink({
      email,
      url,
      expires_at: expiresAt,
      emailSent: outcome.setup_email_sent,
    });
    if (outcome.setup_email_sent) {
      toast.success(i18nT("Setup link emailed to {value0}", { value0: email }));
    } else if (url) {
      if (outcome.setup_email_error) {
        toast.error(
          i18nT("Setup email failed: {value0}", {
            value0: outcome.setup_email_error,
          }),
        );
      }
      await copySetupLink(url);
    }
  }

  async function handleCreateUser(event: FormEvent) {
    event.preventDefault();
    const email = newEmail.trim();
    if (!email) return;
    setCreating(true);
    try {
      const response = await apiFetch<UserCreateResponse>("/admin/users", {
        method: "POST",
        body: JSON.stringify({
          email,
          display_name: newDisplayName.trim() || email.split("@")[0],
          ...(isSystemAdmin && newTenantId ? { tenant_id: newTenantId } : {}),
          projects: Object.entries(newProjects).map(
            ([project_id, role_id]) => ({ project_id, role_id }),
          ),
          group_ids: newGroups,
        }),
      });
      if (response.password_setup_path || response.setup_email_sent) {
        await reportSetupLinkOutcome({
          email: response.email,
          path: response.password_setup_path,
          expiresAt: response.password_setup_expires_at ?? "",
          outcome: response,
        });
      } else {
        toast.success(i18nT("Added {value0} to the organization", { value0: response.email }));
      }
      setNewEmail("");
      setNewDisplayName("");
      setNewProjects({});
      setNewGroups([]);
      setCreateOpen(false);
      load();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Create user failed"),
      );
    } finally {
      setCreating(false);
    }
  }

  async function issuePasswordSetupLink(user: User) {
    if (
      !(await confirm({
        title: defineText("Create setup link for {value0}?", {
          value0: user.email,
        }),
        description: i18nT(
          "Existing sessions are revoked, and the user must set a new password before continuing.",
        ),
        confirmLabel: i18nT("Create setup link"),
      }))
    ) {
      return;
    }
    try {
      const response = await apiFetch<PasswordSetupLinkResponse>(
        `/admin/users/${user.id}/password-setup-link`,
        { method: "POST" },
      );
      await reportSetupLinkOutcome({
        email: user.email,
        path: response.setup_path,
        expiresAt: response.expires_at,
        outcome: response,
      });
      load();
    } catch (err) {
      toast.error(
        err instanceof Error ? err.message : i18nT("Setup link failed"),
      );
    }
  }

  async function handleDelete(user: User) {
    if (
      !(await confirm({
        title: defineText("Delete {value0}?", { value0: user.email }),
        description: i18nT(
          "Deletion is permanent. Deactivate the account instead unless this is cleanup for an unused account.",
        ),
        confirmLabel: i18nT("Delete user"),
        variant: "destructive",
      }))
    ) {
      return;
    }
    try {
      await apiFetch(`/admin/users/${user.id}`, { method: "DELETE" });
      load();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : i18nT("Delete failed"));
    }
  }

  const columns: DataTableColumn<User>[] = [
    {
      key: "email",
      header: defineSourceText("User"),
      sortable: true,
      cell: (user) => <UserCell user={user} />,
    },
    {
      key: "status",
      header: defineSourceText("Status"),
      sortable: true,
      cell: (user) => <StatusCell user={user} />,
    },
    ...(isSystemAdmin
      ? [
          {
            key: "tenant",
            header: defineSourceText("Tenant"),
            cell: (user: User) => (
              <select
                className="w-full max-w-[180px] rounded border border-border bg-background px-2 py-1 text-xs"
                value={user.tenant_id ?? ""}
                disabled={user.id === currentUser?.user_id}
                title={
                  user.id === currentUser?.user_id
                    ? i18nT("You cannot change your own tenant binding")
                    : i18nT("Assign tenant")
                }
                onChange={(event) =>
                  setUserTenant(user, event.target.value || null)
                }
              >
                <option value="">{i18nT("No tenant (system)")}</option>
                {tenants.map((tenant) => (
                  <option key={tenant.id} value={tenant.id}>
                    {tenant.name}
                  </option>
                ))}
              </select>
            ),
          } satisfies DataTableColumn<User>,
        ]
      : []),
    {
      key: "role",
      header: defineSourceText("Administrator"),
      sortable: true,
      cell: (user) =>
        !canChangeAdminStatus ? (
          <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
            {user.is_admin && <IconShieldCheck size={12} />}
            {user.is_admin ? i18nT("Admin") : i18nT("User")}
          </span>
        ) : (
          <ActionTooltip
            label={
              isAdminLockedForUser(user)
                ? defineSourceText(
                    "Admin role is synced from the identity provider",
                  )
                : user.id === currentUser?.user_id && user.is_admin
                  ? defineSourceText("You cannot remove your own admin role")
                  : user.is_admin
                    ? defineSourceText("Remove admin role")
                    : defineSourceText("Grant admin role")
            }
          >
            <Button
              variant={user.is_admin ? "secondary" : "outline"}
              size="xs"
              disabled={
                isAdminLockedForUser(user) ||
                (user.id === currentUser?.user_id && user.is_admin)
              }
              onClick={() => toggleAdmin(user)}
            >
              {user.is_admin && <IconShieldCheck size={12} />}
              {user.is_admin ? i18nT("Admin") : i18nT("User")}
              {isAdminLockedForUser(user) ? i18nT("(IdP)") : ""}
            </Button>
          </ActionTooltip>
        ),
    },
    {
      key: "tenant_roles",
      header: defineSourceText("Roles"),
      cell: (user) => {
        const held = tenantRoles[user.id] ?? [];
        if (held.length === 0) {
          return (
            <span className="text-xs text-muted-foreground">
              {i18nT("None")}
            </span>
          );
        }
        return (
          <span className="flex flex-wrap gap-1">
            {held.map((role) => (
              <span
                key={role.id}
                className="rounded bg-muted px-1.5 py-0.5 text-caption"
                title={
                  role.via_group
                    ? i18nT("Held through a group")
                    : i18nT("Granted directly")
                }
              >
                {role.name}
                {role.via_group && (
                  <span className="text-muted-foreground">
                    {" "}
                    {i18nT("(group)")}
                  </span>
                )}
              </span>
            ))}
          </span>
        );
      },
    },
  ];

  return (
    <div className="flex h-full flex-col gap-4 p-4">
      <AdminPageHeader
        icon={<IconUsers />}
        title={i18nT("Users")}
        description={defineSourceText(
          "Manage account access, admin privileges, setup links, and sessions.",
        )}
        actions={
          <>
            <ActionTooltip label={defineSourceText("Refresh")}>
              <Button
                variant="outline"
                size="icon"
                disabled={loading}
                onClick={load}
              >
                <IconRefresh
                  size={16}
                  className={loading ? "animate-spin" : ""}
                />
              </Button>
            </ActionTooltip>
            {canManageUsers && (
              <Button onClick={() => setCreateOpen(true)}>
                <IconUserPlus size={16} />
                {i18nT("Invite user")}
              </Button>
            )}
          </>
        }
      />

      <div className="grid gap-2 md:grid-cols-4">
        <UserMetric label={defineSourceText("Active users")} value={active} />
        <UserMetric label={defineSourceText("Admins")} value={admins} />
        <UserMetric
          label={defineSourceText("Pending setup")}
          value={pending}
          tone={pending ? "warn" : undefined}
        />
        <UserMetric label={defineSourceText("Inactive")} value={inactive} />
      </div>

      {error && (
        <div className="rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      )}

      <SetupLinkBanner link={setupLink} onCopy={copySetupLink} />

      <div className="min-h-0 flex-1 rounded border bg-card">
        <DataTable
          columns={columns}
          rows={sortedUsers}
          rowKey={(user) => user.id}
          loading={loading}
          emptyState="No users match the current filter"
          search={{
            value: search,
            onChange: setSearch,
            placeholder: i18nT("Search email or name..."),
          }}
          sort={{ value: sort, onChange: setSort }}
          pagination={{
            total,
            offset,
            limit: PAGE_SIZE,
            onPageChange: setOffset,
          }}
          rowActions={(user) => (
            <UserRowActions
              user={user}
              isSelf={user.id === currentUser?.user_id}
              canOpen={canOpen}
              canManageUsers={canManageUsers}
              canActOn={canActOn(user)}
              actorIsAdmin={actorIsAdmin}
              onManageRoles={setRolesUser}
              onRevokeSessions={revokeSessions}
              onPasswordSetupLink={issuePasswordSetupLink}
              onChangeEmail={setEmailUser}
              onToggleActive={toggleActive}
              onDelete={handleDelete}
            />
          )}
        />
      </div>

      <ChangeMemberEmailDialog
        user={emailUser}
        onClose={() => setEmailUser(null)}
      />

      <UserRolesDialog
        user={rolesUser}
        roles={rolesUser ? (tenantRoles[rolesUser.id] ?? []) : []}
        onClose={() => setRolesUser(null)}
        onChanged={load}
      />

      <CreateUserDialog
        open={createOpen}
        creating={creating}
        email={newEmail}
        displayName={newDisplayName}
        onEmailChange={setNewEmail}
        onDisplayNameChange={setNewDisplayName}
        onClose={() => {
          setCreateOpen(false);
          setNewProjects({});
          setNewGroups([]);
        }}
        onSubmit={handleCreateUser}
        tenants={isSystemAdmin ? tenants : undefined}
        tenantId={newTenantId}
        onTenantChange={(tenantId) => {
          setNewTenantId(tenantId);
          setNewProjects({});
          setNewGroups([]);
        }}
        projectTenantId={
          isSystemAdmin ? newTenantId || null : (currentUser?.tenant_id ?? null)
        }
        projects={newProjects}
        onProjectsChange={setNewProjects}
        groups={newGroups}
        onGroupsChange={setNewGroups}
      />
    </div>
  );
}

function sortValue(user: User, key: string): string {
  if (key === "status") return statusSortValue(user);
  if (key === "role") return roleSortValue(user);
  return `${user.email} ${user.display_name}`.toLowerCase();
}
