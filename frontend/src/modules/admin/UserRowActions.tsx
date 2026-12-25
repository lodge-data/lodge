import {
  IconAt,
  IconBell,
  IconHistory,
  IconKey,
  IconLogout2,
  IconTrash,
  IconUserShield,
  IconX,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { defineSourceText } from "@/lib/i18n";
import { ActionTooltip } from "./UserManagementComponents";
import type { User } from "./userManagementTypes";

/** Sign-in methods whose login email Lodge owns; single sign-on accounts take theirs from the identity provider. */
const EMAIL_CHANGEABLE_PROVIDERS = new Set(["local", "google", "microsoft"]);

interface UserRowActionsProps {
  user: User;
  isSelf: boolean;
  canOpen: (path: string) => boolean;
  canManageUsers: boolean;
  canActOn: boolean;
  actorIsAdmin: boolean;
  onManageRoles: (user: User) => void;
  onRevokeSessions: (user: User) => void;
  onPasswordSetupLink: (user: User) => void;
  onChangeEmail: (user: User) => void;
  onToggleActive: (user: User) => void;
  onDelete: (user: User) => void;
}

/** The icon actions at the end of a row in the Users table. */
export function UserRowActions({
  user,
  isSelf,
  canOpen,
  canManageUsers,
  canActOn,
  actorIsAdmin,
  onManageRoles,
  onRevokeSessions,
  onPasswordSetupLink,
  onChangeEmail,
  onToggleActive,
  onDelete,
}: UserRowActionsProps) {
  return (
    <div className="flex justify-end gap-1">
      {canOpen(`/admin/users/${user.id}/notifications`) && (
        <ActionTooltip label={defineSourceText("Notification settings")}>
          <Button asChild size="icon" variant="ghost">
            <Link to={`/admin/users/${user.id}/notifications`}>
              <IconBell size={15} />
            </Link>
          </Button>
        </ActionTooltip>
      )}
      {canOpen("/admin/audit") && (
        <ActionTooltip label={defineSourceText("Audit history")}>
          <Button asChild size="icon" variant="ghost">
            <Link
              to={`/admin/audit?actor_email=${encodeURIComponent(user.email)}`}
            >
              <IconHistory size={15} />
            </Link>
          </Button>
        </ActionTooltip>
      )}
      {canManageUsers && canActOn && user.tenant_id && (
        <ActionTooltip label={defineSourceText("Manage roles")}>
          <Button
            size="icon"
            variant="ghost"
            onClick={() => onManageRoles(user)}
          >
            <IconUserShield size={15} />
          </Button>
        </ActionTooltip>
      )}
      {canActOn && (
        <>
          <ActionTooltip label={defineSourceText("Sign out everywhere")}>
            <Button
              size="icon"
              variant="ghost"
              disabled={isSelf}
              onClick={() => onRevokeSessions(user)}
            >
              <IconLogout2 size={15} />
            </Button>
          </ActionTooltip>
          {actorIsAdmin && user.auth_provider === "local" && (
            <ActionTooltip
              label={defineSourceText("Create password setup link")}
            >
              <Button
                size="icon"
                variant="ghost"
                disabled={isSelf}
                onClick={() => onPasswordSetupLink(user)}
              >
                <IconKey size={15} />
              </Button>
            </ActionTooltip>
          )}
          {actorIsAdmin &&
            user.is_active &&
            EMAIL_CHANGEABLE_PROVIDERS.has(user.auth_provider) && (
              <ActionTooltip label={defineSourceText("Change login email")}>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label={defineSourceText("Change login email")}
                  disabled={isSelf}
                  onClick={() => onChangeEmail(user)}
                >
                  <IconAt size={15} />
                </Button>
              </ActionTooltip>
            )}
          <ActionTooltip
            label={
              user.is_active
                ? defineSourceText("Deactivate account")
                : defineSourceText("Reactivate account")
            }
          >
            <Button
              size="icon"
              variant="ghost"
              disabled={isSelf}
              onClick={() => onToggleActive(user)}
            >
              <IconX size={15} />
            </Button>
          </ActionTooltip>
          <ActionTooltip label={defineSourceText("Delete user")}>
            <Button
              size="icon"
              variant="ghost"
              className="text-destructive"
              disabled={isSelf}
              onClick={() => onDelete(user)}
            >
              <IconTrash size={15} />
            </Button>
          </ActionTooltip>
        </>
      )}
    </div>
  );
}
