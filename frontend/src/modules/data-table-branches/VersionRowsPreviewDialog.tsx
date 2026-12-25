import { useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import {
  TableRowsPreviewTable,
  TableRowsPreviewPager,
} from "./TableRowsPreviewGrid";
import { tableRowsPreviewGridRows } from "./tableRowsPreviewGridRows";
import { useTableRowsPreview } from "./useTableRowsPreview";
import type { DataTableTransactionRead } from "./api";

const PAGE_SIZE = 25;

interface Props {
  tableId: string;
  version: DataTableTransactionRead | null;
  onOpenChange: (open: boolean) => void;
}

/** Read-only rows for one historical commit, opened from the "Preview this
 * version" eye icon.
 *
 * This must never write anything: an earlier version called
 * `PUT /tables/{id}/checkout`, which silently re-pinned the CALLING USER's
 * branch checkout to the historical transaction as a side effect of merely
 * looking -- a personal view setting saved without the user asking for it.
 * Reading through `/tables/{id}/preview?as_of_transaction=...` instead shows
 * the same historical rows with no persisted side effect at all. */
export function VersionRowsPreviewDialog({
  tableId,
  version,
  onOpenChange,
}: Props) {
  const { t: i18nT } = useI18n();
  const [offset, setOffset] = useState(0);
  const state = useTableRowsPreview({
    tableId,
    limit: PAGE_SIZE,
    offset,
    asOfTransaction: version?.id,
    enabled: version !== null,
  });

  return (
    <Dialog
      open={version !== null}
      onOpenChange={(open) => {
        if (!open) setOffset(0);
        onOpenChange(open);
      }}
    >
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Preview this version")}</DialogTitle>
          <DialogDescription>
            {version
              ? i18nT("{version} · committed {date}", {
                  version: version.message || version.id.slice(0, 8),
                  date: new Intl.DateTimeFormat(getActiveLocale(), {
                    dateStyle: "medium",
                    timeStyle: "short",
                  }).format(new Date(version.committed_at)),
                })
              : ""}
          </DialogDescription>
        </DialogHeader>
        {state.status === "loading" ? (
          <div
            className="space-y-1"
            role="status"
            aria-label={i18nT("Loading rows")}
          >
            {Array.from({ length: 5 }, (_, index) => (
              <Skeleton key={index} className="h-7 w-full" />
            ))}
          </div>
        ) : state.status === "denied" ? (
          <p className="text-muted-foreground text-sm">
            {i18nT("Row data for this version is not available for your role.")}
          </p>
        ) : state.status === "error" ? (
          <p className="text-destructive text-xs">{state.message}</p>
        ) : state.page.rows.length === 0 ? (
          <p className="text-muted-foreground text-sm italic">
            {i18nT("This version has no rows.")}
          </p>
        ) : (
          <>
            <TableRowsPreviewTable
              columns={state.page.columns}
              rows={tableRowsPreviewGridRows(state.page)}
            />
            <TableRowsPreviewPager
              offset={offset}
              pageSize={PAGE_SIZE}
              page={state.page}
              onOffsetChange={setOffset}
            />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
