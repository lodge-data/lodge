import {
  IconBell,
  IconBellOff,
  IconBookmarkPlus,
  IconChevronDown,
  IconTrash,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { relativeTime } from "@/modules/activity/verbs";

import type { SavedSearch } from "./savedSearches";
import { useI18n } from "@/lib/i18n";

interface SavedSearchesMenuProps {
  entries: SavedSearch[];
  onApply: (entry: SavedSearch) => void;
  onSaveCurrent: () => void;
  onDelete: (id: string) => void;
  onToggleAlert: (id: string, alertEnabled: boolean) => void;
  onOpen?: () => void;
  /** Disable the save action when the current state is empty
   * (no query + no filters). Applied via the parent. */
  disableSave?: boolean;
  /** Surfaces a fetch/mutation error from the underlying hook so
   * the user sees something happened instead of a silent stall. */
  errorMessage?: string | null;
  /** Set of saved-search ids currently undergoing a PATCH/DELETE.
   * The per-row buttons are disabled while their id is in this set
   * so a double-click can't fire two concurrent mutations. */
  mutatingIds?: ReadonlySet<string>;
}

export function SavedSearchesMenu({
  entries,
  onApply,
  onSaveCurrent,
  onDelete,
  onToggleAlert,
  onOpen,
  disableSave,
  errorMessage,
  mutatingIds,
}: SavedSearchesMenuProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  return (
    <DropdownMenu
      onOpenChange={(open) => {
        if (open) onOpen?.();
      }}
    >
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" className="gap-1.5 text-xs">
          <IconBookmarkPlus className="h-3.5 w-3.5" />
          {i18nRich("Saved")}
          <IconChevronDown className="h-3 w-3 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuItem
          onClick={onSaveCurrent}
          disabled={disableSave}
          className="gap-2 text-sm"
        >
          <IconBookmarkPlus className="h-3.5 w-3.5" />
          {i18nRich("Save current search")}
        </DropdownMenuItem>
        {errorMessage && (
          <div className="px-2 py-1.5 text-xs text-destructive">
            {errorMessage}
          </div>
        )}
        {entries.length > 0 && <DropdownMenuSeparator />}
        {entries.map((entry) => {
          const busy = mutatingIds?.has(entry.id) ?? false;
          // "Alerted X ago" indicator surfaces the most recent
          // dispatch tick when alerts are on; when alerts are off,
          // there's no scheduler running so the timestamp would be
          // misleading (it'd reflect when alerts were last on, not
          // anything about the current state) — hide it.
          const alertedAgo =
            entry.alertEnabled && entry.lastAlertAt
              ? relativeTime(entry.lastAlertAt)
              : null;
          return (
            <DropdownMenuItem
              key={entry.id}
              className="flex items-center justify-between gap-2 text-sm"
              onSelect={() => onApply(entry)}
            >
              <div className="min-w-0 flex-1">
                <div className="truncate">{entry.name}</div>
                {alertedAgo && (
                  <div className="text-xs text-muted-foreground">
                    {i18nRich("Alerted {value0}", { value0: alertedAgo })}
                  </div>
                )}
              </div>
              <div className="flex items-center gap-0.5">
                <button
                  type="button"
                  disabled={busy}
                  aria-label={
                    entry.alertEnabled
                      ? i18nT('Disable alerts for "{value0}"', {
                          value0: entry.name,
                        })
                      : i18nT('Enable alerts for "{value0}"', {
                          value0: entry.name,
                        })
                  }
                  title={
                    entry.alertEnabled
                      ? i18nT(
                          "Alerts on — you'll get a notification when this search picks up new matches",
                        )
                      : i18nT("Click to enable alerts for new matches")
                  }
                  className={
                    (entry.alertEnabled
                      ? "rounded p-0.5 text-amber-500 hover:bg-amber-500/10"
                      : "rounded p-0.5 text-muted-foreground hover:bg-surface-hover") +
                    " disabled:opacity-50 disabled:pointer-events-none"
                  }
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleAlert(entry.id, !entry.alertEnabled);
                  }}
                  onPointerDown={(e) => e.stopPropagation()}
                  onPointerUp={(e) => e.stopPropagation()}
                >
                  {entry.alertEnabled ? (
                    <IconBell className="h-3.5 w-3.5" />
                  ) : (
                    <IconBellOff className="h-3.5 w-3.5" />
                  )}
                </button>
                <button
                  type="button"
                  disabled={busy}
                  aria-label={i18nT('Delete saved search "{value0}"', {
                    value0: entry.name,
                  })}
                  className="rounded p-0.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:opacity-50 disabled:pointer-events-none"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDelete(entry.id);
                  }}
                  // Stop BOTH pointerdown and pointerup from bubbling.
                  // Radix's MenuItem onPointerUp fires
                  // event.currentTarget.click() programmatically when its
                  // own onPointerDown never set isPointerDownRef — so
                  // stopping only pointerdown leaves the onPointerUp
                  // branch active and silently triggers onApply in
                  // addition to the icon's onClick. Stop both to keep
                  // the MenuItem's handler from running at all.
                  onPointerDown={(e) => e.stopPropagation()}
                  onPointerUp={(e) => e.stopPropagation()}
                >
                  <IconTrash className="h-3.5 w-3.5" />
                </button>
              </div>
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
