import { CROSS_PROJECT_TEXT } from "./crossProjectResolutionText";
import { useEffect, useState } from "react";
import {
  IconCircleCheck,
  IconCircleX,
  IconLink,
  IconRestore,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { EntityResolutionDecision } from "@/modules/admin/entityResolutionTypes";
import { apiFetch } from "@/api/client";
import {
  crossProjectOutcomeText,
  projectLabel,
} from "./resolutionDecisionCopy";
import { useI18n } from "@/lib/i18n";
import { ResolutionRecordComparison } from "./ResolutionRecordComparison";
import { displayValue, flattenFacts, humanizePath } from "./resolutionFacts";
import type { OrganizationProject } from "@/hooks/useOrganizationProjects";
import { crossProjectTargetId, projectName } from "./crossProjectResolution";

export type ResolutionDecisionChoice =
  "keep_source" | "keep_candidate" | "link" | "reject";

export function ResolutionDecisionDetailDialog({
  decision,
  projectId,
  projects,
  busy,
  onClose,
  onDecide,
  onRepair,
}: {
  decision: EntityResolutionDecision | null;
  projectId: string;
  /** Projects the reviewer can read, to name the other side of a cross-project match. */
  projects: OrganizationProject[];
  busy: boolean;
  onClose: () => void;
  onDecide: (
    decision: EntityResolutionDecision,
    choice: ResolutionDecisionChoice,
  ) => void;
  onRepair: (decision: EntityResolutionDecision) => void;
}) {
  const { t } = useI18n();
  const targetProjectId = decision ? crossProjectTargetId(decision) : null;
  const targetProject = targetProjectId
    ? projectLabel(projectName(projects, targetProjectId), t)
    : null;
  const outcome = decision
    ? crossProjectOutcomeText(decision, targetProject, t)
    : null;
  const [leftProfile, setLeftProfile] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [rightProfile, setRightProfile] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [profilesLoading, setProfilesLoading] = useState(false);
  const [profileErrors, setProfileErrors] = useState<
    [string | null, string | null]
  >([null, null]);

  useEffect(() => {
    setLeftProfile(null);
    setRightProfile(null);
    setProfileErrors([null, null]);
    if (!decision) return;
    const controller = new AbortController();
    setProfilesLoading(true);
    // A cross-project candidate is read in the project that owns it.
    const sides: Array<[string | null, string]> = [
      [decision.source_entity_id, projectId],
      [
        decision.candidate_entity_id,
        crossProjectTargetId(decision) ?? projectId,
      ],
    ];
    void Promise.allSettled(
      sides.map(([id, owner]) =>
        id
          ? apiFetch<Record<string, unknown>>(
              `/ontology/entities/${encodeURIComponent(id)}?project_id=${encodeURIComponent(owner)}&relationship_limit=1000&facet_limit=2000`,
              { signal: controller.signal },
            )
          : Promise.reject(new Error("No entity ID was recorded")),
      ),
    ).then((results) => {
      if (controller.signal.aborted) return;
      const [left, right] = results;
      if (left?.status === "fulfilled") setLeftProfile(left.value);
      if (right?.status === "fulfilled") setRightProfile(right.value);
      setProfileErrors([
        left?.status === "rejected" ? errorMessage(left.reason) : null,
        right?.status === "rejected" ? errorMessage(right.reason) : null,
      ]);
      setProfilesLoading(false);
    });
    return () => controller.abort();
  }, [decision, projectId]);

  return (
    <Dialog
      open={decision !== null}
      onOpenChange={(open) => !open && onClose()}
    >
      <DialogContent className="flex h-[calc(100vh-2rem)] max-h-[46rem] max-w-5xl flex-col gap-0 overflow-hidden p-0">
        {decision ? (
          <>
            <DialogHeader className="shrink-0 border-b border-border px-5 py-4 pr-12">
              <DialogTitle>Review resolution decision</DialogTitle>
              <DialogDescription>
                Compare the complete entity records and supporting evidence
                before making a decision.
              </DialogDescription>
            </DialogHeader>

            <div className="min-h-0 flex-1 overflow-y-auto p-5">
              <ResolutionRecordComparison
                profilesLoading={profilesLoading}
                left={{
                  side: "Left entity",
                  entityId: decision.source_entity_id,
                  snapshot: decision.source_entity_snapshot,
                  profile: leftProfile,
                  profileError: profileErrors[0],
                }}
                right={{
                  side: targetProject
                    ? t(CROSS_PROJECT_TEXT.rightEntityIn, {
                        project: targetProject,
                      })
                    : "Right entity",
                  entityId: decision.candidate_entity_id,
                  snapshot: decision.candidate_entity_snapshot,
                  profile: rightProfile,
                  profileError: profileErrors[1],
                }}
              />

              <section className="mt-4 border border-border">
                <h3 className="border-b border-border px-3 py-2 text-label font-medium tracking-wide text-muted-foreground">
                  Match evidence
                </h3>
                <dl className="divide-y divide-border text-sm">
                  <Fact label="Evidence type" value={decision.evidence_label} />
                  <Fact
                    label="Evidence value"
                    value={decision.evidence_value}
                  />
                  <Fact label="Source" value={decision.source_kind} />
                  {targetProject ? (
                    <Fact
                      label={t(CROSS_PROJECT_TEXT.otherProject)}
                      value={targetProject}
                    />
                  ) : null}
                  {outcome ? (
                    <Fact
                      label={t(CROSS_PROJECT_TEXT.outcome)}
                      value={outcome}
                    />
                  ) : null}
                  <Fact
                    label="Formula score"
                    value={formatNumber(decision.score)}
                  />
                  <Fact
                    label="Predicted outcome"
                    value={decision.predicted_outcome}
                  />
                  <Fact
                    label="Predicted confidence"
                    value={formatConfidence(decision.predicted_confidence)}
                  />
                  <Fact label="Explanation" value={decision.explanation} />
                  <Fact
                    label="Adjudicator rationale"
                    value={decision.evidence?.adjudication?.rationale}
                  />
                  <Fact
                    label="Adjudicator model"
                    value={decision.evidence?.adjudication?.model}
                  />
                  <Fact label="Decision note" value={decision.decision_note} />
                </dl>
                <NestedFacts
                  title="Prediction details"
                  value={decision.prediction_metadata}
                />
                <NestedFacts
                  title="Complete evidence"
                  value={decision.evidence}
                />
              </section>
            </div>

            <DialogFooter className="shrink-0 border-t border-border px-5 py-3">
              {decision.status === "proposed" && targetProject ? (
                <>
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => onDecide(decision, "reject")}
                  >
                    <IconCircleX className="h-4 w-4 text-rose-600" />
                    {t(CROSS_PROJECT_TEXT.notTheSame)}
                  </Button>
                  <Button
                    disabled={busy}
                    onClick={() => onDecide(decision, "link")}
                  >
                    <IconLink className="h-4 w-4" />
                    {t(CROSS_PROJECT_TEXT.linkTo, { project: targetProject })}
                  </Button>
                </>
              ) : decision.status === "proposed" ? (
                <>
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => onDecide(decision, "reject")}
                  >
                    <IconCircleX className="h-4 w-4 text-rose-600" />
                    Keep separate
                  </Button>
                  <Button
                    disabled={busy}
                    onClick={() => onDecide(decision, "keep_source")}
                  >
                    <IconCircleCheck className="h-4 w-4" />
                    Merge, keep left
                  </Button>
                  <Button
                    disabled={busy}
                    onClick={() => onDecide(decision, "keep_candidate")}
                  >
                    <IconCircleCheck className="h-4 w-4" />
                    Merge, keep right
                  </Button>
                </>
              ) : decision.status === "accepted" && decision.reversible ? (
                <Button disabled={busy} onClick={() => onRepair(decision)}>
                  <IconRestore className="h-4 w-4" />
                  Separate merged entities
                </Button>
              ) : (
                <Button variant="outline" onClick={onClose}>
                  Close
                </Button>
              )}
            </DialogFooter>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

function NestedFacts({ title, value }: { title: string; value: unknown }) {
  const facts = flattenFacts(value);
  if (!facts.length) return null;
  return (
    <div className="border-t border-border">
      <h4 className="px-3 pt-2 text-label font-medium text-muted-foreground">
        {title}
      </h4>
      <dl className="divide-y divide-border text-sm">
        {facts.map(([label, fact]) => (
          <Fact key={label} label={humanizePath(label)} value={fact} />
        ))}
      </dl>
    </div>
  );
}

function Fact({ label, value }: { label: string; value: unknown }) {
  return (
    <div className="grid grid-cols-[12rem_minmax(0,1fr)] gap-4 px-4 py-2">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words text-xs">{displayValue(value)}</dd>
    </div>
  );
}

function formatNumber(value: number | null | undefined): string {
  return typeof value === "number" ? String(value) : "—";
}

function formatConfidence(value: number | null): string {
  return typeof value === "number" ? `${(value * 100).toFixed(1)}%` : "—";
}

function errorMessage(value: unknown): string {
  return value instanceof Error ? value.message : String(value);
}
