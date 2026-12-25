import { IconLoader2, IconTrash, IconUsers } from "@tabler/icons-react";
import type { FormEvent, ReactNode } from "react";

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
import { formatTimestamp } from "@/lib/formatTimestamp";
import type { Group, GroupMember, UserLookupRow } from "./AdminGroups";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

export function GroupMetric({
  label,
  value,
}: {
  label: string;
  value: number;
}) {
  return (
    <div className="min-w-0 border-l border-border/80 px-3 py-1">
      <div className="truncate text-caption font-medium text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 truncate font-mono text-sm font-semibold leading-5">
        {value.toLocaleString(getActiveLocale())}
      </div>
    </div>
  );
}

export function GroupIdentityCell({
  group,
  selected,
}: {
  group: Group;
  selected: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-2">
        <span className="truncate font-medium text-foreground">
          {group.name}
        </span>
        {selected && <Badge variant="secondary">{i18nT("selected")}</Badge>}
      </div>
      <div className="truncate text-muted-foreground">
        {group.description || i18nT("No description")}
      </div>
    </div>
  );
}

export function CreateGroupDialog({
  open,
  creating,
  name,
  description,
  onNameChange,
  onDescriptionChange,
  onClose,
  onSubmit,
}: {
  open: boolean;
  creating: boolean;
  name: string;
  description: string;
  onNameChange: (value: string) => void;
  onDescriptionChange: (value: string) => void;
  onClose: () => void;
  onSubmit: (event: FormEvent) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT("Create group")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Groups let project admins grant one role to a named set of users.",
            )}
          </DialogDescription>
        </DialogHeader>
        <form
          id="create-group-form"
          className="flex flex-col gap-3"
          onSubmit={onSubmit}
        >
          <label className="flex flex-col gap-1 text-xs font-medium">
            {i18nT("Name")}
            <Input
              value={name}
              onChange={(event) => onNameChange(event.target.value)}
              placeholder={i18nT("Data Stewards")}
              maxLength={128}
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {i18nT("Description")}
            <Input
              value={description}
              onChange={(event) => onDescriptionChange(event.target.value)}
              placeholder={i18nT("Who belongs here and why")}
              maxLength={4096}
            />
          </label>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {i18nT("Cancel")}
          </Button>
          <Button type="submit" form="create-group-form" disabled={creating}>
            {creating && <IconLoader2 size={14} className="animate-spin" />}{" "}
            {i18nT("{value0} Create group", { value0: " " })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function GroupMembersList({
  loading,
  members,
  search,
  searchMatches,
  onSearchChange,
  onAddMember,
  onRemoveMember,
}: {
  loading: boolean;
  members: GroupMember[];
  search: string;
  searchMatches: UserLookupRow[];
  onSearchChange: (value: string) => void;
  /** Omitted when the caller may not change membership: read-only list. */
  onAddMember?: (userId: string) => void;
  onRemoveMember?: (member: GroupMember) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div>
      {onAddMember && (
        <div className="relative">
          <Input
            value={search}
            onChange={(event) => onSearchChange(event.target.value)}
            placeholder={i18nT("Add or invite by email...")}
            className="text-xs"
          />
          {searchMatches.length > 0 && (
            <ul className="absolute left-0 right-0 z-20 mt-1 max-h-52 overflow-auto rounded border border-border bg-card text-sm shadow">
              {searchMatches.map((user) => (
                <li key={user.id}>
                  <button
                    type="button"
                    onClick={() => onAddMember(user.id)}
                    className="block w-full px-2 py-1.5 text-left hover:bg-surface-hover"
                  >
                    <span className="font-medium">
                      {user.display_name ?? user.email}
                    </span>
                    {user.display_name && (
                      <span className="ml-2 text-xs text-muted-foreground">
                        {user.email}
                      </span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {loading && members.length === 0 ? (
        <div className="mt-3 text-xs text-muted-foreground">
          {i18nT("Loading members...")}
        </div>
      ) : members.length === 0 ? (
        <div className="mt-3 rounded border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
          {i18nT("No members yet.")}
        </div>
      ) : (
        <ul className="mt-3 divide-y divide-border rounded border border-border">
          {members.map((member) => (
            <li
              key={member.id}
              className="flex items-center justify-between gap-3 px-3 py-2"
            >
              <div className="min-w-0">
                <div className="truncate text-sm font-medium">
                  {member.display_name ?? member.email ?? i18nT("Unknown user")}
                </div>
                <div className="truncate text-xs text-muted-foreground">
                  {member.email ??
                    i18nT("Added {value0}", {
                      value0: formatTimestamp(member.added_at),
                    })}
                </div>
              </div>
              {onRemoveMember && (
                <ActionTooltip label={defineSourceText("Remove from group")}>
                  <Button
                    size="icon"
                    variant="ghost"
                    onClick={() => onRemoveMember(member)}
                    aria-label={i18nT("Remove {value0}", {
                      value0:
                        member.display_name ?? member.email ?? i18nT("user"),
                    })}
                  >
                    <IconTrash size={14} />
                  </Button>
                </ActionTooltip>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function ActionTooltip({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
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

export function EmptyGroupIllustration() {
  return <IconUsers size={24} className="mx-auto text-muted-foreground" />;
}
