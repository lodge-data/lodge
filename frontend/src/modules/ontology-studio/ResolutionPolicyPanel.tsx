import { ModelStartupNotice } from "@/modules/models/ModelStartupNotice";
import { IconEdit, IconPlayerPlay } from "@tabler/icons-react";

import { ResolutionConstraints } from "./ResolutionConstraints";
import { Button } from "@/components/ui/button";
import { formatNumber, useI18n } from "@/lib/i18n";
import {
  draftFromContract,
  type ResolutionContract,
  type ResolutionScoringMethod,
} from "./resolutionWorkbenchApi";

const METHOD_LABELS: Record<ResolutionScoringMethod, string> = {
  deterministic: "Exact identifiers and saved rules",
  fellegi_sunter: "Fellegi–Sunter scoring formula",
  configured_model: "Configured resolution model",
  codex: "Codex adjudication",
};

export function ResolutionPolicyPanel({
  entityTypeLabel,
  contract,
  onEdit,
  onNewRun,
}: {
  entityTypeLabel: string;
  contract: ResolutionContract | null;
  onEdit: () => void;
  onNewRun: () => void;
}) {
  const { locale } = useI18n();
  const draft = draftFromContract(contract);
  const modelLabel = draft.configuredModelId
    ? draft.configuredModelId.replaceAll("_", " ").replaceAll("-", " ")
    : "No model selected";

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden">
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-3">
        <div className="min-w-0">
          <p className="truncate text-xs font-medium">Resolution setup</p>
          <p className="truncate text-[10px] text-muted-foreground">
            {contract ? `Contract v${contract.version}` : "Not configured"}
            {contract && !contract.enabled ? " · disabled" : ""}
          </p>
        </div>
        <Button size="sm" variant="outline" className="ml-auto h-7" onClick={onEdit}>
          <IconEdit className="h-3.5 w-3.5" />
          {contract ? "Edit setup" : "Configure"}
        </Button>
        <Button size="sm" className="h-7" onClick={onNewRun}>
          <IconPlayerPlay className="h-3.5 w-3.5" />
          New run
        </Button>
      </div>

      {!contract ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 text-center">
          <p className="text-sm font-medium">No resolution setup for {entityTypeLabel}</p>
          <p className="mt-1 max-w-sm text-xs text-muted-foreground">
            Configure scope, matching, evidence, and review in a short guided flow.
          </p>
          <Button className="mt-4" onClick={onEdit}>Configure resolution</Button>
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <dl className="divide-y divide-border text-xs">
            <WorkbenchRow label="Scope" value={`Every ${entityTypeLabel} in this project`} detail="Project-wide, regardless of source" />
            <WorkbenchRow label="Matching" value={METHOD_LABELS[draft.scoringMethod]} detail={draft.scoringMethod === "configured_model" ? modelLabel : draft.scoringMethod === "fellegi_sunter" ? `${draft.comparisonFields.length} comparison fields` : undefined} />
            <WorkbenchRow label="Exact evidence" value={draft.hardIdentifiers.join(", ") || "No exact identifier namespaces"} />
            <WorkbenchRow label="Supporting evidence" value={draft.weakIdentifiers.join(", ") || "No supporting identifier namespaces"} />
            <WorkbenchRow label="Name rules" value="All saved decisions applied" detail="Edit them in the Name rules tab" />
            <WorkbenchRow label="Automatic decisions" value={`Confidence ${draft.autoApplyConfidence.toFixed(2)} or higher`} detail={`${formatNumber(draft.qaSampleSize, locale)} candidate QA sample`} />
            <WorkbenchRow label="Uncertain cases" value={draft.reviewMode === "llm" ? "Codex, then manual review" : "Manual review"} />
          </dl>
          {draft.scoringMethod === "configured_model" ? <div className="border-y px-3 py-2"><ModelStartupNotice m3 /></div> : null}
          <ResolutionConstraints rules={draft.cannotLinkRules} />
        </div>
      )}
    </div>
  );
}

function WorkbenchRow({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="grid grid-cols-[8.5rem_minmax(0,1fr)] gap-3 px-3 py-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0">
        <span className="block break-words font-medium">{value}</span>
        {detail ? <span className="mt-0.5 block text-[10px] text-muted-foreground">{detail}</span> : null}
      </dd>
    </div>
  );
}
