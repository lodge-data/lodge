import { CROSS_PROJECT_TEXT } from "./crossProjectResolutionText";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { OrganizationProject } from "@/hooks/useOrganizationProjects";
import {
  snapshotName,
  type EntityResolutionDecision,
} from "@/modules/admin/entityResolutionTypes";
import {
  crossProjectTargetId,
  projectName,
} from "./crossProjectResolution";
import { crossProjectOutcomeText, projectLabel } from "./resolutionDecisionCopy";

/** The review queue's rows. A cross-project row names the other project. */
export function ResolutionDecisionTable({
  decisions,
  projects,
  loading,
  error,
  decisionStatus,
  onSelect,
}: {
  decisions: EntityResolutionDecision[];
  projects: OrganizationProject[];
  loading: boolean;
  error: string | null;
  decisionStatus: string;
  onSelect: (decision: EntityResolutionDecision) => void;
}) {
  const { t } = useI18n();
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <table className="w-full table-fixed text-left text-xs">
        <thead className="sticky top-0 border-b border-border bg-background text-[11px] text-muted-foreground">
          <tr>
            <th className="w-[26%] px-3 py-1.5 font-medium">Entity</th>
            <th className="w-[26%] px-3 py-1.5 font-medium">Candidate</th>
            <th className="px-2 py-1.5 font-medium">Evidence</th>
            <th className="w-20 px-3 py-1.5 text-right font-medium">
              Decision
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {decisions.map((decision) => {
            const targetId = crossProjectTargetId(decision);
            const targetName = targetId
              ? projectLabel(projectName(projects, targetId), t)
              : null;
            return (
              <tr
                key={decision.id}
                className="cursor-pointer hover:bg-muted/40"
                onClick={() => onSelect(decision)}
              >
                <td className="truncate px-3 py-1.5">
                  {snapshotName(decision.source_entity_snapshot)}
                </td>
                <td className="px-3 py-1.5">
                  <span className="block truncate">
                    {snapshotName(decision.candidate_entity_snapshot)}
                  </span>
                  {targetId ? (
                    <span
                      className="block truncate text-[10px] text-muted-foreground"
                      data-testid="cross-project-target"
                    >
                      {t(CROSS_PROJECT_TEXT.inProject, { project: targetName })}
                    </span>
                  ) : null}
                </td>
                <td className="truncate px-2 py-1.5 text-muted-foreground">
                  {targetId
                    ? crossProjectOutcomeText(decision, targetName, t) ??
                      t(CROSS_PROJECT_TEXT.crossProjectMatch)
                    : decision.evidence_label ||
                      decision.predicted_outcome ||
                      "Candidate match"}
                </td>
                <td className="px-3 py-1.5">
                  <div className="flex justify-end">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-6 px-2 text-[10px]"
                      onClick={(event) => {
                        event.stopPropagation();
                        onSelect(decision);
                      }}
                    >
                      Review
                    </Button>
                  </div>
                </td>
              </tr>
            );
          })}
          {loading && decisions.length === 0 ? (
            <tr>
              <td
                colSpan={4}
                role="status"
                className="px-3 py-5 text-center text-muted-foreground"
              >
                Loading decisions…
              </td>
            </tr>
          ) : null}
          {!loading && !error && decisions.length === 0 ? (
            <tr>
              <td
                colSpan={4}
                className="px-3 py-5 text-center text-muted-foreground"
              >
                No {decisionStatus} decisions.
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}
