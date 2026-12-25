import { useEffect, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useI18n } from "@/lib/i18n";
import { isTenantAdminRole, type RoleDefinition } from "./accessControlTypes";
import { accessControlRequest } from "./accessControlApi";
import type { User } from "./userManagementTypes";

/** One of a user's tenant-wide roles, as the users listing reports it. */
export interface UserTenantRole {
  id: string;
  key: string;
  name: string;
  via_group: boolean;
}

type DialogUser = Pick<User, "id" | "email" | "display_name" | "tenant_id">;

/**
 * Grant and revoke a person's tenant-wide roles from the Users page.
 *
 * The same grant routes the Access Control role editor uses
 * (POST/DELETE /admin/roles/{id}/grants). A role is offered only when the
 * caller holds every capability it carries, the ceiling those routes enforce,
 * so nothing here is refused after the fact. Roles a person holds through a
 * group are shown but changed on the group, and the built-in Tenant admin
 * role follows the account's administrator setting.
 */
export function UserRolesDialog({
  user,
  roles,
  onClose,
  onChanged,
}: {
  user: DialogUser | null;
  roles: UserTenantRole[];
  onClose: () => void;
  onChanged: () => Promise<void> | void;
}) {
  const { t: i18nT } = useI18n();
  const { mayConfer } = useAdminCan();
  // The tenant role catalog, per tenant (a system admin lists users of every
  // tenant), kept across opens so each row does not refetch it.
  const [catalogs, setCatalogs] = useState<Record<string, RoleDefinition[]>>(
    {},
  );
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const tenantKey = user?.tenant_id ?? "";
  const available: RoleDefinition[] | undefined = catalogs[tenantKey];

  useEffect(() => {
    if (!user || catalogs[tenantKey]) return;
    let disposed = false;
    setLoadError(null);
    // Roles and grants are the user's own tenant's, so every call names it.
    apiFetch<{ roles: RoleDefinition[] }>(
      "/admin/roles?scope=tenant",
      accessControlRequest(user.tenant_id),
    )
      .then((body) => {
        if (disposed) return;
        setCatalogs((current) => ({
          ...current,
          [tenantKey]: body.roles.filter((role) => role.scope === "tenant"),
        }));
      })
      .catch((cause: unknown) => {
        if (disposed) return;
        setLoadError(
          cause instanceof Error
            ? cause.message
            : i18nT("Failed to load roles"),
        );
      });
    return () => {
      disposed = true;
    };
  }, [user, tenantKey, catalogs, i18nT]);

  // role id -> held through a group (true) or granted directly (false). The
  // listing reports a role once, as direct when both apply.
  const held = new Map(roles.map((role) => [role.id, role.via_group]));

  const roleNote = (role: RoleDefinition): string => {
    if (isTenantAdminRole(role)) {
      return i18nT("Follows the Administrator setting in the Users list.");
    }
    if (held.get(role.id) === true) {
      return i18nT("Held through a group; change it on the group.");
    }
    if (!role.capabilities.every(mayConfer)) {
      return i18nT(
        "Carries authority you do not hold, so you cannot grant or remove it.",
      );
    }
    return (
      role.description ||
      i18nT("{count, plural, one {# capability} other {# capabilities}}", {
        count: role.capabilities.length,
      })
    );
  };

  const changeable = (role: RoleDefinition): boolean =>
    !isTenantAdminRole(role) &&
    held.get(role.id) !== true &&
    role.capabilities.every(mayConfer);

  const toggle = async (role: RoleDefinition) => {
    if (!user) return;
    const granted = held.get(role.id) === false;
    setBusy(role.id);
    try {
      if (granted) {
        await apiFetch(
          `/admin/roles/${role.id}/grants?user_id=${encodeURIComponent(user.id)}`,
          accessControlRequest(user.tenant_id, { method: "DELETE" }),
        );
        toast.success(i18nT("Role removed"));
      } else {
        await apiFetch(
          `/admin/roles/${role.id}/grants`,
          accessControlRequest(user.tenant_id, {
            method: "POST",
            body: JSON.stringify({ user_id: user.id }),
          }),
        );
        toast.success(i18nT("Role granted"));
      }
      await onChanged();
    } catch (cause: unknown) {
      toast.error(
        cause instanceof Error ? cause.message : i18nT("Role change failed"),
      );
    } finally {
      setBusy(null);
    }
  };

  const body = (() => {
    if (available === undefined && loadError) {
      return <p className="text-sm text-destructive">{loadError}</p>;
    }
    if (available === undefined) {
      return (
        <p className="text-sm text-muted-foreground">
          {i18nT("Loading roles…")}
        </p>
      );
    }
    if (available.length === 0) {
      return (
        <p className="text-sm text-muted-foreground">
          {i18nT(
            "No tenant roles are defined yet. Create one in Access Control.",
          )}
        </p>
      );
    }
    return (
      <ul className="divide-y divide-border rounded border border-border">
        {available.map((role) => (
          <li key={role.id} className="flex items-start gap-3 px-3 py-2">
            <input
              type="checkbox"
              className="mt-1 h-4 w-4"
              checked={held.has(role.id)}
              disabled={!changeable(role) || busy !== null}
              onChange={() => void toggle(role)}
              aria-label={role.name}
            />
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{role.name}</div>
              <div className="text-xs text-muted-foreground">
                {roleNote(role)}
              </div>
            </div>
          </li>
        ))}
      </ul>
    );
  })();

  return (
    <Dialog open={user !== null} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {i18nT("Roles for {value0}", {
              value0: user?.display_name || user?.email || "",
            })}
          </DialogTitle>
          <DialogDescription>
            {i18nT(
              "Tenant-wide roles decide what this person can administer. Project access is set on each project's Members page.",
            )}
          </DialogDescription>
        </DialogHeader>
        {body}
      </DialogContent>
    </Dialog>
  );
}
