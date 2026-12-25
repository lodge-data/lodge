/* eslint-disable react-refresh/only-export-components */
import { IconCopy, IconLoader2 } from "@tabler/icons-react";
import { type FormEvent } from "react";
import {
  atPlanLimit,
  PlanLimitNotice,
  usePlanLimits,
} from "@/components/PlanLimitNotice";

import { Badge } from "@/components/ui/badge";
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
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { InviteGroups } from "./InviteGroups";
import { InviteProjects, type ProjectSelections } from "./InviteProjects";
import { AdminMetricTile } from "./adminUxControls";
import type { TenantOption } from "@/hooks/useAdminTenants";
import type { SetupLinkState, User } from "./userManagementTypes";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function UserCell({ user }: { user: User }) {
  return (
    <div className="min-w-0">
      <div className="truncate font-medium text-foreground">{user.email}</div>
      <div className="truncate text-muted-foreground">{user.display_name}</div>
    </div>
  );
}

export function StatusCell({ user }: { user: User }) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <Badge variant={user.is_active ? "secondary" : "outline"}>
        {user.is_active ? i18nT("active") : i18nT("inactive")}
      </Badge>
      {user.force_password_change && (
        <Badge
          variant="outline"
          className="border-amber-300 text-amber-700 dark:border-amber-800 dark:text-amber-300"
        >
          {i18nT("setup pending")}
        </Badge>
      )}
      <Badge variant="outline">{user.auth_provider}</Badge>
    </div>
  );
}

export function UserMetric({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "warn";
}) {
  return (
    <AdminMetricTile
      label={label}
      value={value.toLocaleString(getActiveLocale())}
      tone={tone === "warn" ? "warn" : "neutral"}
    />
  );
}

export function SetupLinkBanner({
  link,
  onCopy,
}: {
  link: SetupLinkState | null;
  onCopy: (url: string) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (!link) return null;
  return (
    <div className="rounded border bg-card p-3 text-sm">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="font-medium">
            {link.emailSent
              ? i18nT("Invite emailed to {value0}", { value0: link.email })
              : link.email}
          </div>
          <div className="text-xs text-muted-foreground">
            {link.expires_at
              ? i18nT("Setup link expires {value0}", {
                  value0: new Date(link.expires_at).toLocaleString(
                    getActiveLocale(),
                  ),
                })
              : i18nT("Setup link ready")}
          </div>
        </div>
        {link.url ? (
          <Button variant="outline" size="sm" onClick={() => onCopy(link.url!)}>
            <IconCopy size={14} />
            {i18nRich("Copy")}
          </Button>
        ) : null}
      </div>
      {link.url ? (
        <Input
          readOnly
          value={link.url}
          className="mt-2 font-mono text-xs text-muted-foreground"
          onFocus={(event) => event.currentTarget.select()}
        />
      ) : null}
    </div>
  );
}

export function CreateUserDialog({
  open,
  creating,
  email,
  displayName,
  onEmailChange,
  onDisplayNameChange,
  onClose,
  onSubmit,
  tenants,
  tenantId,
  onTenantChange,
  projectTenantId,
  projects,
  onProjectsChange,
  groups,
  onGroupsChange,
}: {
  open: boolean;
  creating: boolean;
  email: string;
  displayName: string;
  onEmailChange: (value: string) => void;
  onDisplayNameChange: (value: string) => void;
  onClose: () => void;
  onSubmit: (event: FormEvent) => void;
  /** System-admin-only tenant picker; omit to hide (tenant-scoped
   * admins always create users in their own tenant). */
  tenants?: TenantOption[];
  tenantId?: string;
  onTenantChange?: (value: string) => void;
  projectTenantId: string | null;
  projects: ProjectSelections;
  onProjectsChange: (value: ProjectSelections) => void;
  groups: string[];
  onGroupsChange: (value: string[]) => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  // A tenant administrator invites into their own organization, whose plan
  // may cap users. A system administrator picks the organization instead.
  const planLimits = usePlanLimits(open && !tenants);
  const usersFull = atPlanLimit(planLimits, "users");
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT("Invite user")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Create a local account with a one-time password setup link. The link is emailed to the user when email delivery is configured, otherwise you copy and share it yourself.",
            )}
          </DialogDescription>
        </DialogHeader>
        <PlanLimitNotice limits={planLimits} resource="users" />
        <form
          id="create-user-form"
          className="flex flex-col gap-3"
          onSubmit={onSubmit}
        >
          <label className="flex flex-col gap-1 text-xs font-medium">
            {i18nT("Email")}
            <Input
              type="email"
              value={email}
              onChange={(event) => onEmailChange(event.target.value)}
              placeholder={i18nT("new.user@example.com")}
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {i18nT("Display name")}
            <Input
              value={displayName}
              onChange={(event) => onDisplayNameChange(event.target.value)}
              placeholder={i18nT("Defaults to the email prefix")}
            />
          </label>
          {tenants && tenants.length > 0 && onTenantChange && (
            <label className="flex flex-col gap-1 text-xs font-medium">
              {i18nRich("Tenant")}
              <select
                className="rounded border border-border bg-background px-2 py-1.5 text-sm"
                value={tenantId ?? ""}
                onChange={(event) => onTenantChange(event.target.value)}
              >
                {tenants.map((tenant) => (
                  <option key={tenant.id} value={tenant.id}>
                    {tenant.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {open && (
            <InviteGroups
              tenantId={projectTenantId}
              selected={groups}
              onChange={onGroupsChange}
            />
          )}
          {open && (
            <InviteProjects
              tenantId={projectTenantId}
              selections={projects}
              onChange={onProjectsChange}
            />
          )}
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {i18nT("Cancel")}
          </Button>
          <Button
            type="submit"
            form="create-user-form"
            disabled={
              creating ||
              usersFull ||
              Object.values(projects).some((role) => !role)
            }
          >
            {creating && <IconLoader2 size={14} className="animate-spin" />}{" "}
            {i18nT("{value0} Create user", { value0: " " })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function ActionTooltip({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export function statusSortValue(user: User): string {
  if (!user.is_active) return "2-inactive";
  if (user.force_password_change) return "1-pending";
  return "0-active";
}

export function roleSortValue(user: User): string {
  return user.is_admin ? "0-admin" : "1-user";
}
