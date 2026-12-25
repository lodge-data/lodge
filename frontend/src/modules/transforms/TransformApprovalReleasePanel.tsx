import {
  IconCircleCheck,
  IconCircleX,
  IconLoader2,
  IconRocket,
} from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { type AssetVersionSummary } from "@/modules/versions/api";
import { VersionHistorySection } from "@/modules/versions/VersionHistorySection";
import { useAuth } from "@/providers/AuthProvider";
import {
  approveTransformApprovalProposal,
  createTransformApprovalProposal,
  denyTransformApprovalProposal,
  fetchTransform,
  fetchTransformApprovalProposals,
  type TransformApprovalProposal,
  type TransformSummary,
} from "./api";
import {
  ApprovalStatusBadge,
  ProductionPin,
} from "./approvalRelease/ReleaseStatus";
import {
  defineSourceText,
  useI18n,
  defineText,
  getActiveLocale,
} from "@/lib/i18n";

import type { LocalizedText } from "@/lib/i18n";

interface Props {
  transform: TransformSummary;
  versionReloadKey: number;
  onRestored: (restored: unknown) => void;
  onTransformUpdated: (transform: TransformSummary) => void;
}

type ProposalState =
  | { status: "loading" }
  | { status: "ready"; proposals: TransformApprovalProposal[] }
  | { status: "error"; message: LocalizedText };

type DecisionTarget = {
  proposal: TransformApprovalProposal;
  action: "approve" | "deny";
};

export function TransformApprovalReleasePanel({
  transform,
  versionReloadKey,
  onRestored,
  onTransformUpdated,
}: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { user } = useAuth();
  const entitlements = useProjectEntitlements(transform.project_id);
  const canApprove = entitlements.has("transform.approve");
  const canRestore = entitlements.has("transform.restore");
  const canEdit = entitlements.has("transform.write");
  const [proposalState, setProposalState] = useState<ProposalState>({
    status: "loading",
  });
  const [proposalReloadKey, setProposalReloadKey] = useState(0);
  const [proposalVersion, setProposalVersion] =
    useState<AssetVersionSummary | null>(null);
  const [proposalReason, setProposalReason] = useState("");
  const [proposalError, setProposalError] = useState<string | null>(null);
  const [creatingProposal, setCreatingProposal] = useState(false);
  const [decisionTarget, setDecisionTarget] = useState<DecisionTarget | null>(
    null,
  );
  const [decisionNote, setDecisionNote] = useState("");
  const [decisionError, setDecisionError] = useState<string | null>(null);
  const [deciding, setDeciding] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setProposalState({ status: "loading" });
    fetchTransformApprovalProposals(transform.id, {
      limit: 50,
      signal: controller.signal,
    })
      .then((proposals) => {
        setProposalState({ status: "ready", proposals });
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setProposalState({
          status: "error",
          message:
            err instanceof Error
              ? err.message
              : defineText("Failed to load approval proposals"),
        });
      });
    return () => controller.abort();
  }, [proposalReloadKey, transform.id]);

  const proposals = useMemo(
    () => (proposalState.status === "ready" ? proposalState.proposals : []),
    [proposalState],
  );
  const pendingProposal = proposals.find((p) => p.status === "pending");
  const publishedProposal = proposals.find(
    (p) =>
      p.status === "approved" &&
      p.version_id !== null &&
      p.version_id === transform.published_version_id,
  );
  const pendingByVersionId = useMemo(() => {
    const map = new Map<string, TransformApprovalProposal>();
    for (const proposal of proposals) {
      if (proposal.status === "pending" && proposal.version_id) {
        map.set(proposal.version_id, proposal);
      }
    }
    return map;
  }, [proposals]);

  async function refreshTransform() {
    onTransformUpdated(await fetchTransform(transform.id));
  }

  async function submitProposal() {
    if (!proposalVersion || creatingProposal) return;
    setCreatingProposal(true);
    setProposalError(null);
    try {
      await createTransformApprovalProposal(transform.id, {
        versionId: proposalVersion.id,
        reason: proposalReason,
      });
      setProposalVersion(null);
      setProposalReason("");
      setProposalReloadKey((key) => key + 1);
      toast.success(
        i18nT("Release proposed for v{value0}", {
          value0: proposalVersion.version_number,
        }),
      );
    } catch (err) {
      setProposalError(
        err instanceof Error ? err.message : defineSourceText("Failed to propose release"),
      );
    } finally {
      setCreatingProposal(false);
    }
  }

  async function submitDecision() {
    if (!decisionTarget || deciding) return;
    setDeciding(true);
    setDecisionError(null);
    try {
      if (decisionTarget.action === "approve") {
        await approveTransformApprovalProposal(
          transform.id,
          decisionTarget.proposal.id,
          { note: decisionNote },
        );
        await refreshTransform();
        toast.success(
          i18nT("v{value0} published for this transform", {
            value0: decisionTarget.proposal.version_number,
          }),
        );
      } else {
        await denyTransformApprovalProposal(
          transform.id,
          decisionTarget.proposal.id,
          { note: decisionNote },
        );
        toast.success(
          i18nT("Release proposal for v{value0} denied", {
            value0: decisionTarget.proposal.version_number,
          }),
        );
      }
      setDecisionTarget(null);
      setDecisionNote("");
      setProposalReloadKey((key) => key + 1);
    } catch (err) {
      setDecisionError(
        err instanceof Error ? err.message : defineSourceText("Failed to record decision"),
      );
    } finally {
      setDeciding(false);
    }
  }

  function renderVersionActions(version: AssetVersionSummary) {
    if (!canEdit) return null;
    const pendingForVersion = pendingByVersionId.get(version.id);
    const isPublished = transform.published_version_id === version.id;
    if (isPublished) {
      return (
        <Button size="sm" variant="ghost" disabled>
          {i18nT("Published")}
        </Button>
      );
    }
    if (pendingForVersion) {
      return (
        <Button size="sm" variant="ghost" disabled>
          {i18nT("Pending review")}
        </Button>
      );
    }
    return (
      <Button
        size="sm"
        variant="outline"
        disabled={Boolean(pendingProposal)}
        onClick={() => {
          setProposalVersion(version);
          setProposalReason("");
          setProposalError(null);
        }}
        data-testid={`transform-propose-release-v${version.version_number}`}
      >
        <IconRocket className="h-3 w-3" />
        {i18nRich("Propose release")}
      </Button>
    );
  }

  return (
    <div className="flex min-h-0 flex-col gap-4 overflow-auto xl:grid xl:grid-cols-[minmax(0,1fr)_360px]">
      <VersionHistorySection
        kind="transform"
        assetId={transform.id}
        allowSnapshotNow={canEdit}
        allowRestore={canRestore}
        allowDiff
        reloadKey={versionReloadKey}
        onRestored={onRestored}
        highlightedVersionId={transform.published_version_id}
        renderVersionActions={renderVersionActions}
        className="min-h-0 shrink-0"
      />
      <Card className="shrink-0" data-testid="transform-release-approvals">
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <IconRocket className="h-4 w-4" />
            {i18nT("Release approvals")}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <ProductionPin
            transform={transform}
            versionNumber={publishedProposal?.version_number ?? null}
          />
          {proposalState.status === "loading" && (
            <p className="text-muted-foreground text-sm">
              {i18nT("Loading approvals...")}
            </p>
          )}
          {proposalState.status === "error" && (
            <p
              className="text-destructive text-sm"
              data-testid="transform-release-approvals-error"
            >
              {i18nT(proposalState.message)}
            </p>
          )}
          {proposalState.status === "ready" && proposals.length === 0 && (
            <p
              className="text-muted-foreground text-sm"
              data-testid="transform-release-approvals-empty"
            >
              {i18nT("No release proposals yet.")}
            </p>
          )}
          {proposalState.status === "ready" && proposals.length > 0 && (
            <ul className="space-y-2" data-testid="transform-release-list">
              {proposals.map((proposal) => (
                <li
                  key={proposal.id}
                  className="border-border rounded-md border p-3 text-sm"
                  data-testid={`transform-release-proposal-${proposal.version_number}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium">
                      {i18nRich("v {value0}", {
                        value0: proposal.version_number,
                      })}
                    </span>
                    <ApprovalStatusBadge status={proposal.status} />
                  </div>
                  <div className="text-muted-foreground mt-1 text-xs">
                    {i18nT("Proposed {value0}", {
                      value0: new Date(proposal.proposed_at).toLocaleString(
                        getActiveLocale(),
                      ),
                    })}
                  </div>
                  {proposal.reason && (
                    <p className="mt-2 whitespace-pre-wrap text-xs">
                      {proposal.reason}
                    </p>
                  )}
                  {proposal.decided_at && (
                    <p className="text-muted-foreground mt-2 text-xs">
                      {i18nRich("Decided {value0}", {
                        value0: new Date(proposal.decided_at).toLocaleString(
                          getActiveLocale(),
                        ),
                      })}
                    </p>
                  )}
                  {proposal.decision_note && (
                    <p className="mt-2 whitespace-pre-wrap text-xs">
                      {proposal.decision_note}
                    </p>
                  )}
                  {proposal.status === "pending" && canApprove && (
                    <div className="mt-3 flex flex-wrap justify-end gap-2">
                      {proposal.proposed_by === user?.user_id && (
                        <span
                          className="text-muted-foreground self-center text-xs"
                          data-testid={`transform-release-self-review-v${proposal.version_number}`}
                        >
                          {i18nT("Waiting for another admin")}
                        </span>
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={proposal.proposed_by === user?.user_id}
                        onClick={() => {
                          setDecisionTarget({ proposal, action: "deny" });
                          setDecisionNote("");
                          setDecisionError(null);
                        }}
                        data-testid={`transform-deny-release-v${proposal.version_number}`}
                      >
                        <IconCircleX className="h-3 w-3" />
                        {i18nT("Deny")}
                      </Button>
                      <Button
                        size="sm"
                        disabled={proposal.proposed_by === user?.user_id}
                        onClick={() => {
                          setDecisionTarget({ proposal, action: "approve" });
                          setDecisionNote("");
                          setDecisionError(null);
                        }}
                        data-testid={`transform-approve-release-v${proposal.version_number}`}
                      >
                        <IconCircleCheck className="h-3 w-3" />
                        {i18nT("Approve")}
                      </Button>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Dialog
        open={proposalVersion !== null}
        onOpenChange={(open) => {
          if (!open) {
            setProposalVersion(null);
            setProposalReason("");
            setProposalError(null);
          }
        }}
      >
        <DialogContent data-testid="transform-propose-release-dialog">
          <DialogHeader>
            <DialogTitle>
              {i18nRich("Propose v {value0} for release", {
                value0: proposalVersion?.version_number ?? "",
              })}
            </DialogTitle>
            <DialogDescription>
              {i18nT("Submit this checkpoint for production approval.")}
            </DialogDescription>
          </DialogHeader>
          <label
            className="text-muted-foreground text-xs"
            htmlFor="release-reason"
          >
            {i18nT("Reason")}
          </label>
          <textarea
            id="release-reason"
            value={proposalReason}
            onChange={(event) => setProposalReason(event.target.value)}
            className="border-input bg-background min-h-28 rounded-md border px-3 py-2 text-sm"
            maxLength={4096}
            data-testid="transform-propose-release-reason"
          />
          {proposalError && (
            <p
              className="text-destructive text-sm"
              data-testid="transform-propose-release-error"
            >
              {proposalError}
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline" disabled={creatingProposal}>
                {i18nT("Cancel")}
              </Button>
            </DialogClose>
            <Button
              onClick={submitProposal}
              disabled={creatingProposal || !proposalVersion}
              data-testid="transform-propose-release-submit"
            >
              {creatingProposal && (
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
              )}{" "}
              {i18nRich("Submit proposal")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={decisionTarget !== null}
        onOpenChange={(open) => {
          if (!open) {
            setDecisionTarget(null);
            setDecisionNote("");
            setDecisionError(null);
          }
        }}
      >
        <DialogContent data-testid="transform-release-decision-dialog">
          <DialogHeader>
            <DialogTitle>
              {i18nRich("{value0} v {value1}", {
                value0:
                  decisionTarget?.action === "approve" ? i18nT("Approve") : i18nT("Deny"),
                value1: decisionTarget?.proposal.version_number ?? "",
              })}
            </DialogTitle>
            <DialogDescription>
              {i18nT("Record the release decision for this checkpoint.")}
            </DialogDescription>
          </DialogHeader>
          <label
            className="text-muted-foreground text-xs"
            htmlFor="release-decision-note"
          >
            {i18nT("Decision note")}
          </label>
          <textarea
            id="release-decision-note"
            value={decisionNote}
            onChange={(event) => setDecisionNote(event.target.value)}
            className="border-input bg-background min-h-28 rounded-md border px-3 py-2 text-sm"
            maxLength={4096}
            data-testid="transform-release-decision-note"
          />
          {decisionError && (
            <p
              className="text-destructive text-sm"
              data-testid="transform-release-decision-error"
            >
              {decisionError}
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="outline" disabled={deciding}>
                {i18nT("Cancel")}
              </Button>
            </DialogClose>
            <Button
              variant={
                decisionTarget?.action === "deny" ? "destructive" : "default"
              }
              onClick={submitDecision}
              disabled={deciding || !decisionTarget}
              data-testid="transform-release-decision-submit"
            >
              {deciding && <IconLoader2 className="h-3.5 w-3.5 animate-spin" />}
              {decisionTarget?.action === "deny"
                ? i18nT("Deny")
                : i18nT("Approve")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
