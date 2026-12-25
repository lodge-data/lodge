import { IconChecklist } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import { CompactIconButton } from "@/components/ui/compact-icon-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ApprovalsBadge } from "@/modules/approvals/ApprovalsBadge";
import { ApprovalsQueue } from "@/modules/approvals/ApprovalsQueue";
import { usePendingApprovalCount } from "@/modules/approvals/usePendingApprovalCount";
import { defineSourceText, useI18n } from "@/lib/i18n";

/** Toolbar entry point to the approvals queue: a compact icon button with a
 * live pending-count badge that opens the queue in a dialog, so operators
 * can decide proposals without leaving the surface they are working in.
 * Hosted by the Automation Builder and the Operations workspace, which is
 * where a rule-proposed run comes to rest. Owns its open state and count
 * polling so host components stay out of the poll's render loop. */
export function ApprovalsToolbarButton({
  projectId,
  count: hostCount,
  openRequest = 0,
  requestedRunId,
  hideTrigger = false,
}: {
  projectId: string | undefined;
  /**
   * Supplied when the host already polls the count for its own chrome.
   * Without this a host that shows the number elsewhere runs a second
   * interval against the same endpoint and renders the same figure twice.
   */
  count?: number;
  /** Increment to open the queue after a nearby workflow creates a request. */
  openRequest?: number;
  /** Pending run that caused the dialog to open; it appears first. */
  requestedRunId?: string;
  /**
   * Render only the dialog, opened through ``openRequest``. App Workspaces
   * use this: apps present approvals in their own UI, so a standing button
   * over the app is chrome in the way, and the dialog remains only as the
   * fallback for a run an app created without handling its approval.
   */
  hideTrigger?: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  const ownCount = usePendingApprovalCount(
    hostCount === undefined && !hideTrigger ? projectId : undefined,
  );
  const count = hostCount ?? ownCount;
  useEffect(() => {
    if (openRequest > 0) setOpen(true);
  }, [openRequest]);
  return (
    <>
      {hideTrigger ? null : (
        <CompactIconButton
          label={defineSourceText("Needs your OK")}
          tooltip={defineSourceText(
            "Review items that need your OK without leaving this workspace",
          )}
          onClick={() => setOpen(true)}
          size={count > 0 ? "xs" : "icon-xs"}
          aria-description={count > 0 ? i18nT("{value0} pending", { value0: count }) : undefined}
          disabled={!projectId}
        >
          <IconChecklist className="h-4 w-4" />
          <ApprovalsBadge count={count} className="shrink-0" />
        </CompactIconButton>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[85vh] flex-col overflow-hidden sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>{i18nT("Approvals")}</DialogTitle>
            <DialogDescription>
              {i18nT(
                "Pending operations proposed in this project. Decisions here are the same as on the Approvals page.",
              )}
            </DialogDescription>
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            {projectId ? (
              <ApprovalsQueue
                projectId={projectId}
                requestedRunId={requestedRunId}
              />
            ) : null}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
