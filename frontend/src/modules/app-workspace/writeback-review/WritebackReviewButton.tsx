import {
  IconAlertTriangle,
  IconCircleCheck,
  IconLock,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { extractErrorMessage } from "@/api/response";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogTrigger } from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";

import { reviewHasContent, reviewNeedsAttention } from "./model";
import type { ReloadReview, WritebackReview } from "./types";
import { useReviewHeadline } from "./useReviewText";
import { WritebackReviewDialog } from "./WritebackReviewDialog";

function Trigger({
  review,
  toolbar,
}: {
  review: WritebackReview;
  toolbar: boolean;
}) {
  const { t: i18nT } = useI18n();
  const { title, summary } = useReviewHeadline(review);
  const attention = reviewNeedsAttention(review);
  const readOnlyOnly =
    !attention && summary.fields === 0 && summary.readOnlyFields > 0;
  const Icon = attention
    ? IconAlertTriangle
    : readOnlyOnly
      ? IconLock
      : IconCircleCheck;
  const tone = attention
    ? "text-amber-700 dark:text-amber-400"
    : readOnlyOnly
      ? "text-muted-foreground"
      : "text-emerald-700 dark:text-emerald-400";
  const button = (
    <DialogTrigger asChild>
      <Button
        type="button"
        variant="ghost"
        size={toolbar ? "icon-xs" : "xs"}
        aria-label={
          toolbar
            ? i18nT("Source write-back: {value0}", { value0: title })
            : undefined
        }
        data-testid="writeback-review-open"
        className={
          toolbar ? tone : "h-auto max-w-full whitespace-normal py-1 text-left"
        }
      >
        <Icon className={`shrink-0 ${tone}`} aria-hidden />
        {toolbar ? null : (
          <span className="underline underline-offset-2">{title}</span>
        )}
      </Button>
    </DialogTrigger>
  );
  return toolbar ? <ShellTooltip label={title}>{button}</ShellTooltip> : button;
}

/**
 * The write-back review behind one button: amber when edits will not reach a
 * source, green when every edit does. The inline form (publish dialogs)
 * appears only when something needs attention.
 */
export function WritebackReviewButton({
  review,
  projectId,
  reload,
  toolbar = false,
}: {
  review: WritebackReview | null | undefined;
  projectId: string;
  /** Reads the review again; fixes and returning to the tab call it. */
  reload: ReloadReview;
  toolbar?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState(review);
  useEffect(() => setCurrent(review), [review]);

  const refresh = useCallback(async () => {
    try {
      const next = await reload();
      if (next !== undefined) setCurrent(next);
    } catch (failure) {
      toast.error(
        extractErrorMessage(
          failure,
          i18nT("Could not refresh source write-back"),
        ),
      );
    }
  }, [i18nT, reload]);

  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  if (!current) return null;
  // Kept while open, so the last fix shows its green rows instead of closing the review.
  if (
    !open &&
    (toolbar ? !reviewHasContent(current) : !reviewNeedsAttention(current))
  )
    return null;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Trigger review={current} toolbar={toolbar} />
      {open ? (
        <WritebackReviewDialog
          review={current}
          projectId={projectId}
          reload={refresh}
        />
      ) : null}
    </Dialog>
  );
}
