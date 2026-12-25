import { Link } from "react-router-dom";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { Project } from "./useAdminProjects";

export function IconAction({
  to,
  label,
  icon,
}: {
  to: string;
  label: string;
  icon: React.ReactNode;
}) {
  return (
    <ActionTooltip label={label}>
      <Link
        to={to}
        className="inline-flex h-8 items-center justify-center rounded px-2 text-muted-foreground hover:bg-surface-hover hover:text-foreground"
        aria-label={label}
      >
        {icon}
      </Link>
    </ActionTooltip>
  );
}

export function ActionTooltip({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side="bottom" sideOffset={4}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}

export function ComplianceBadges({ project }: { project: Project }) {
  const { t: i18nT } = useI18n();
  const exportClassification =
    typeof project.export_controls?.classification === "string"
      ? project.export_controls.classification
      : null;
  const badges = [
    project.ferpa_protected
      ? { label: i18nT("FERPA"), tone: "amber" as const }
      : null,
    project.irb_metadata
      ? { label: irbBadgeLabel(project.irb_metadata), tone: "blue" as const }
      : null,
    exportClassification && exportClassification !== "none"
      ? { label: exportClassification, tone: "red" as const }
      : null,
    project.active_entity_graph_revision_id
      ? { label: i18nT("Ontology"), tone: "green" as const }
      : null,
  ].filter(Boolean) as {
    label: string;
    tone: "amber" | "blue" | "green" | "red";
  }[];

  if (badges.length === 0) {
    return <span className="text-muted-foreground">—</span>;
  }
  return (
    <div className="flex flex-wrap gap-1">
      {badges.map((badge) => (
        <span
          key={badge.label}
          className={cn(
            "rounded border px-1.5 py-0.5 text-caption font-medium",
            badge.tone === "amber" &&
              "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-200",
            badge.tone === "blue" &&
              "border-blue-500/30 bg-blue-500/10 text-blue-700 dark:text-blue-200",
            badge.tone === "green" &&
              "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-200",
            badge.tone === "red" &&
              "border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-200",
          )}
        >
          {badge.label}
        </span>
      ))}
    </div>
  );
}

function irbBadgeLabel(metadata: Record<string, unknown>): string {
  const expiration =
    typeof metadata.expiration_date === "string"
      ? metadata.expiration_date
      : null;
  if (!expiration) return defineSourceText("IRB");
  const expiresAt = new Date(expiration).getTime();
  if (Number.isNaN(expiresAt)) return defineSourceText("IRB");
  return expiresAt > Date.now() ? defineSourceText("IRB active") : defineSourceText("IRB expired");
}

