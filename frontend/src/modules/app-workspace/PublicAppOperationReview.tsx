import { useEffect, useState } from "react";
import { apiFetch, ApiRequestError } from "@/api/client";
import { getApiEnvironmentContext, setApiEnvironmentContext, type ApiEnvironmentContext } from "@/api/environmentContext";
import { Button } from "@/components/ui/button";
import { DeferredToaster } from "@/components/ui/deferred-toaster";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { isAwaitingReview, type OperationRunSummary } from "@/modules/approvals/api";
import { OperationReviewCard } from "@/modules/approvals/OperationReviewCard";
import { ConfirmProvider } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { PublicAppTransport } from "./publicAppBridge";
import { clearPublicReview, publicReviewScope, rememberPublicReview } from "./publicAppReviewRequest";
import { AppApiFailureError } from "./appApiErrors";

export interface PublicAppReviewSelection { runId: string | null; sequence: number }

type ReviewState =
  | { key: string; status: "ready"; run: OperationRunSummary }
  | { key: string; status: "signed_out" }
  | { key: string; status: "failed"; message: string };

/** App code can select a request, but only Lodge's ordinary signed-in APIs
 * supply the review card and execute a human's confirmed decision. */
export function PublicAppOperationReview({
  publication, selection, transport, onClose,
}: {
  publication: string;
  selection: PublicAppReviewSelection | null;
  transport: PublicAppTransport;
  onClose: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<ReviewState | null>(null);
  const [revision, setRevision] = useState(0);
  const key = selection ? `${selection.sequence}:${selection.runId}:${revision}` : "";
  useEffect(() => {
    if (!selection?.runId) return;
    const controller = new AbortController();
    const runId = selection.runId;
    let installed: ApiEnvironmentContext | null = null;
    let previous: ApiEnvironmentContext | null = null;
    void (async () => {
      try {
        const { projectId, tenantId } = await publicReviewScope(transport, runId, controller.signal);
        controller.signal.throwIfAborted();
        previous = getApiEnvironmentContext();
        installed = { projectId, tenantId, environmentId: null };
        setApiEnvironmentContext(installed);
        // No app bearer, workspace header, or human-review override is sent.
        const run = await apiFetch<OperationRunSummary>(
          `/ontology/operation-runs/${runId}?${new URLSearchParams({ project_id: projectId })}`,
          { signal: controller.signal },
        );
        if (run.id !== runId || run.project_id !== projectId || run.tenant_id !== tenantId || run.project_branch_id !== null) {
          throw new Error(defineSourceText("This action is not available."));
        }
        if (!controller.signal.aborted) {
          clearPublicReview(publication);
          setState({ key, status: "ready", run });
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        setState((error instanceof ApiRequestError || error instanceof AppApiFailureError) && error.status === 401
          ? { key, status: "signed_out" }
          : { key, status: "failed", message: error instanceof Error ? error.message : defineSourceText("This action could not be loaded.") });
      }
    })();
    return () => {
      controller.abort();
      if (installed && getApiEnvironmentContext() === installed) setApiEnvironmentContext(previous);
    };
  }, [key, publication, selection, transport]);

  const shown = selection?.runId ? (state?.key === key ? state : null) : { status: "signed_out" as const };
  function close() {
    clearPublicReview(publication);
    onClose();
  }
  return (
    <ConfirmProvider key={`${publication}:${selection?.sequence}:${selection?.runId}`}>
      <Dialog open={selection !== null} onOpenChange={(open) => { if (!open) close(); }}>
        <DialogContent className="flex max-h-[85vh] flex-col overflow-hidden sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle>{selection?.runId ? i18nT("Review action") : i18nT("Sign in to Lodge")}</DialogTitle>
            <DialogDescription>{i18nT("Use your Lodge account and its existing permissions.")}</DialogDescription>
          </DialogHeader>
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            {!shown ? <p role="status">{i18nT("Loading...")}</p> : shown.status === "signed_out" ? (
              <div className="space-y-3">
                <p className="text-sm">{selection?.runId
                  ? i18nT("Sign in to review this action.")
                  : i18nT("Sign in, then choose the action again.")}</p>
                <Button asChild><a
                  href={`/login?${new URLSearchParams({ next: `/a/${publication}` })}`}
                  onClick={() => { if (selection?.runId) rememberPublicReview(publication, selection.runId); }}
                >{i18nT("Sign in")}</a></Button>
              </div>
            ) : shown.status === "failed" ? (
              <div className="space-y-3">
                <p role="alert" className="text-sm">{i18nT(shown.message)}</p>
                <Button onClick={() => setRevision((value) => value + 1)}>{i18nT("Try again")}</Button>
              </div>
            ) : isAwaitingReview(shown.run.status) ? (
              <OperationReviewCard run={shown.run} onDone={() => setRevision((value) => value + 1)} />
            ) : <p role="status" className="text-sm">{i18nT("This action is no longer waiting for review.")}</p>}
          </div>
        </DialogContent>
      </Dialog>
      <DeferredToaster position="bottom-right" />
    </ConfirmProvider>
  );
}
