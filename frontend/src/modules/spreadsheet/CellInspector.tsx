import { useMemo } from "react";
import { IconArrowsMaximize, IconCopy } from "@tabler/icons-react";
import { toast } from "sonner";

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { IconAction } from "@/components/ui/icon-action";
import { JsonTree } from "@/components/ui/json-tree";
import { useI18n } from "@/lib/i18n";
import { parseJsonContainer } from "@/lib/jsonContainer";
import type { InspectedCell } from "./inspectedCell";

/** The one-line preview never needs more than this much of a long value. */
const PREVIEW_CHARACTERS = 200;

function CellValue({ value }: { value: string }) {
  const { t } = useI18n();
  const json = useMemo(() => parseJsonContainer(value), [value]);
  if (json) return <JsonTree value={json} />;
  if (value === "")
    return (
      <p className="text-sm text-muted-foreground">
        {t("This cell is empty.")}
      </p>
    );
  return <p className="whitespace-pre-wrap break-words text-sm">{value}</p>;
}

/**
 * Shows the selected cell of a read-only grid in full: a one-line preview
 * above the grid, and a dialog with the whole value, JSON as a collapsible
 * tree. Read-only grids refuse editing, so this is how a long or nested
 * value is read.
 */
export function CellInspector({
  cell,
  open,
  onOpenChange,
}: {
  cell: InspectedCell | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useI18n();
  const title = cell
    ? cell.column
      ? `${cell.address} · ${cell.column}`
      : cell.address
    : "";
  const preview = cell?.value.slice(0, PREVIEW_CHARACTERS) ?? "";
  async function copy() {
    if (!cell) return;
    try {
      await navigator.clipboard.writeText(cell.value);
      toast.success(t("Copied"));
    } catch {
      toast.error(t("Copy failed"));
    }
  }
  return (
    <>
      <div
        className="flex min-h-8 min-w-0 items-center gap-2 border-b px-3 text-xs"
        data-testid="cell-inspector-bar"
      >
        {cell ? (
          <>
            <span className="shrink-0 font-medium">{title}</span>
            <span
              className="min-w-0 flex-1 truncate text-muted-foreground"
              title={preview}
            >
              {preview || t("Empty")}
            </span>
            <IconAction
              label={t("Copy cell value")}
              tooltip={t("Copy")}
              size="row"
              onClick={() => void copy()}
            >
              <IconCopy className="size-4" aria-hidden />
            </IconAction>
            <IconAction
              label={t("Open the full cell value")}
              tooltip={t("Expand")}
              size="row"
              onClick={() => onOpenChange(true)}
            >
              <IconArrowsMaximize className="size-4" aria-hidden />
            </IconAction>
          </>
        ) : (
          <span className="text-muted-foreground">
            {t(
              "Select a cell to read it. Double-click or press Enter to see all of it.",
            )}
          </span>
        )}
      </div>
      <Dialog open={open && cell !== null} onOpenChange={onOpenChange}>
        <DialogContent className="max-h-[80vh] max-w-2xl overflow-hidden">
          <DialogHeader>
            <DialogTitle className="break-words">{title}</DialogTitle>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-auto">
            {cell && <CellValue value={cell.value} />}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
