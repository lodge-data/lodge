import {
  ShellArchiveIcon,
  ShellCheckboxIcon,
  ShellSquareIcon,
  ShellTrashIcon,
  ShellXIcon,
} from "@/components/layout/ShellIcons";
import { IconLoader2 } from "@tabler/icons-react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";

interface BulkActionBarProps {
  selectedCount: number;
  /** Total number of currently visible (loaded) assets — what
   * "Select all" would expand to. */
  visibleCount: number;
  deletableCount: number;
  /** Selected assets that are not already archived — what Archive acts on. */
  archivableCount: number;
  onSelectAll: () => void;
  onClear: () => void;
  onDelete: () => void;
  onArchive: () => void;
  status?: string | null;
  disabled?: boolean;
}

/** Thin bar that appears between the filter/sort controls and the
 * asset list once one or more rows are selected. The delete action is
 * disabled unless the selection includes at least one kind that has
 * a delete API today; a subtitle tells the user why a mixed-kind
 * selection can't fully delete.
 *
 * "Select all" expands the selection to every currently-loaded asset.
 * When the entire visible set is already selected the same button
 * collapses to "Clear" — one slot, two states, so the bar stays tight.
 */
export function BulkActionBar({
  selectedCount,
  visibleCount,
  deletableCount,
  archivableCount,
  onSelectAll,
  onClear,
  onDelete,
  onArchive,
  status,
  disabled,
}: BulkActionBarProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const nonDeletable = selectedCount - deletableCount;
  const allSelected = visibleCount > 0 && selectedCount >= visibleCount;
  return (
    <div
      className="bg-muted/50 border-border flex items-center gap-3 border-y px-6 py-2 text-sm"
      data-testid="bulk-action-bar"
    >
      {i18nRich("<tag0> {value0} of {value1} selected</tag0>", {
        value0: selectedCount,
        value1: visibleCount,
        tag0: (chunks) => (
          <span className="font-medium" data-testid="bulk-selected-count">
            {chunks}
          </span>
        ),
      })}
      {nonDeletable > 0 && (
        <span className="text-muted-foreground text-xs">
          {i18nRich("( {value0} can't be deleted)", { value0: nonDeletable })}
        </span>
      )}
      {status ? (
        <span
          className="text-muted-foreground flex min-w-0 items-center gap-1.5 text-xs"
          role="status"
          aria-live="polite"
          data-testid="bulk-action-status"
        >
          <IconLoader2
            className="h-3.5 w-3.5 shrink-0 animate-spin"
            aria-hidden="true"
          />
          <span className="truncate">{status}</span>
        </span>
      ) : null}
      <div className="ml-auto flex items-center gap-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={allSelected ? onClear : onSelectAll}
          data-testid={allSelected ? "bulk-clear" : "bulk-select-all"}
          disabled={disabled || visibleCount === 0}
          title={
            allSelected
              ? i18nT("Clear selection (Esc)")
              : i18nT("Select all {value0} loaded (Cmd/Ctrl+A)", {
                  value0: visibleCount,
                })
          }
        >
          {allSelected ? (
            <>
              <ShellSquareIcon className="mr-1 h-3.5 w-3.5" />
              {i18nT("Clear")}
            </>
          ) : (
            <>
              <ShellCheckboxIcon className="mr-1 h-3.5 w-3.5" />
              {i18nT("Select all")}
            </>
          )}
        </Button>
        {!allSelected && selectedCount > 0 && (
          <Button
            variant="ghost"
            size="sm"
            onClick={onClear}
            data-testid="bulk-clear"
            disabled={disabled}
            title={i18nT("Clear selection (Esc)")}
          >
            <ShellXIcon className="mr-1 h-3.5 w-3.5" />
            {i18nRich("Clear")}
          </Button>
        )}
        <Button
          variant="outline"
          size="sm"
          onClick={onArchive}
          disabled={disabled || archivableCount === 0}
          data-testid="bulk-archive"
          title={
            archivableCount === 0
              ? i18nT("Every selected asset is already archived")
              : undefined
          }
        >
          <ShellArchiveIcon className="mr-1 h-3.5 w-3.5" />
          {i18nRich("Archive {value0}", {
            value0: archivableCount > 0 ? archivableCount : "",
          })}
        </Button>
        <Button
          variant="destructive"
          size="sm"
          onClick={onDelete}
          disabled={disabled || deletableCount === 0}
          data-testid="bulk-delete"
        >
          <ShellTrashIcon className="mr-1 h-3.5 w-3.5" />
          {i18nRich("Delete {value0}", {
            value0: deletableCount > 0 ? deletableCount : "",
          })}
        </Button>
      </div>
    </div>
  );
}
