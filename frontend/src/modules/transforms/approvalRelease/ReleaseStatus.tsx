import { Badge } from "@/components/ui/badge";
import type { TransformApprovalProposal, TransformSummary } from "../api";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";

export function ProductionPin({
  transform,
  versionNumber,
}: {
  transform: TransformSummary;
  versionNumber: number | null;
}) {
  const { t: i18nT } = useI18n();
  if (!transform.published_version_id) {
    return (
      <div
        className="bg-muted/40 rounded-md border p-3 text-sm"
        data-testid="transform-release-unpublished"
      >
        <div className="font-medium">{i18nT("No published version")}</div>
        <div className="text-muted-foreground mt-1 text-xs">
          {i18nT("Propose a checkpoint to start production review.")}
        </div>
      </div>
    );
  }
  return (
    <div
      className="rounded-md border border-emerald-500/30 bg-emerald-500/10 p-3 text-sm"
      data-testid="transform-release-published"
    >
      <div className="font-medium text-emerald-700 dark:text-emerald-300">
        {versionNumber
          ? i18nT("Published v{value0}", { value0: versionNumber })
          : i18nT("Published version pinned")}
      </div>
      <div className="text-muted-foreground mt-1 text-xs">
        {i18nT("Approved {value0}", {
          value0: formatNullableDate(transform.published_at),
        })}
      </div>
    </div>
  );
}

export function ApprovalStatusBadge({
  status,
}: {
  status: TransformApprovalProposal["status"];
}) {
  const { t: i18nT } = useI18n();
  if (status === "approved") {
    return (
      <Badge
        variant="secondary"
        className="bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
      >
        {i18nT("Approved")}
      </Badge>
    );
  }
  if (status === "denied") {
    return <Badge variant="destructive">{i18nT("Denied")}</Badge>;
  }
  return <Badge variant="outline">{i18nT("Pending")}</Badge>;
}

function formatNullableDate(value: string | null) {
  return value
    ? new Date(value).toLocaleString(getActiveLocale())
    : defineSourceText("just now");
}
