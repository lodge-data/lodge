import { CROSS_PROJECT_TEXT } from "./crossProjectResolutionText";
import {
  snapshotName,
  type EntityResolutionDecision,
} from "@/modules/admin/entityResolutionTypes";
import type { useI18n } from "@/lib/i18n";
import { crossProjectOutcome, isLinkResult } from "./crossProjectResolution";
import type { ResolutionDecisionChoice } from "./ResolutionDecisionDetailDialog";
import type { ResolutionDecisionResult } from "./resolutionWorkbenchApi";

type Translate = ReturnType<typeof useI18n>["t"];

/** The other project's name, or "another project" when the reader cannot see it. */
export function projectLabel(name: string | null, t: Translate): string {
  return name ?? t(CROSS_PROJECT_TEXT.anotherProject);
}

/** What the confirmation asks before a review decision is sent. */
export function decisionConfirmation(
  decision: EntityResolutionDecision,
  choice: ResolutionDecisionChoice,
  targetProject: string | null,
  t: Translate,
): { title: string; description: string; confirmLabel: string } {
  if (choice === "link") {
    return {
      title: t(CROSS_PROJECT_TEXT.linkTitle),
      description: t(
        CROSS_PROJECT_TEXT.linkDescription,
        {
          source: snapshotName(decision.source_entity_snapshot),
          record: snapshotName(decision.candidate_entity_snapshot),
          project: projectLabel(targetProject, t),
        },
      ),
      confirmLabel: t(CROSS_PROJECT_TEXT.linkRecords),
    };
  }
  const choiceLabel = {
    keep_source: "merge these entities and keep the left record",
    keep_candidate: "merge these entities and keep the right record",
    reject: "keep these entities separate",
  }[choice];
  return {
    title: "Confirm resolution decision",
    description: `This will ${choiceLabel}. The decision is recorded in the audit trail.`,
    confirmLabel: choice === "reject" ? "Keep separate" : "Confirm merge",
  };
}

/**
 * What to tell the reviewer once the decision is saved. ``notice`` stays on
 * screen above the queue; ``null`` when the toast says everything.
 */
export function decisionOutcome(
  result: ResolutionDecisionResult,
  decision: EntityResolutionDecision,
  choice: ResolutionDecisionChoice,
  targetProject: string | null,
  t: Translate,
): { saved: string; notice: string | null } {
  if (isLinkResult(result)) {
    const saved = t(CROSS_PROJECT_TEXT.linkedTo, {
      record: snapshotName(decision.candidate_entity_snapshot),
      project: projectLabel(targetProject, t),
    });
    return { saved, notice: saved };
  }
  const saved =
    choice === "reject"
      ? "Match rejected"
      : choice === "link"
        ? t(CROSS_PROJECT_TEXT.recordsLinked)
        : "Merge accepted";
  const withheld = "type" in result && result.type === "committed_action";
  return {
    saved,
    notice: withheld ? `${saved}. Result details are restricted.` : null,
  };
}

/** What a reviewed cross-project pair became; ``null`` when it is not one. */
export function crossProjectOutcomeText(
  decision: EntityResolutionDecision,
  targetProject: string | null,
  t: Translate,
): string | null {
  const outcome = crossProjectOutcome(decision);
  if (outcome === "linked") {
    return t(CROSS_PROJECT_TEXT.linkedIn, {
      project: projectLabel(targetProject, t),
    });
  }
  return outcome === "not_the_same" ? t(CROSS_PROJECT_TEXT.notTheSame) : null;
}
