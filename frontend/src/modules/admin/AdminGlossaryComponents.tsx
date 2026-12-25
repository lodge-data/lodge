import type { LocalizedText } from "@/lib/i18n";
/* eslint-disable react-refresh/only-export-components */
import {
  IconAlertTriangle,
  IconCheck,
  IconCircleDashed,
  IconHierarchy2,
  IconRotateClockwise,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import type { ReactNode } from "react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { formatDateTime, formatNumber, formatRelativeAge } from "@/lib/format";
import { cn } from "@/lib/utils";
import { AdminMetricTile } from "./adminUxControls";
import { defineText, defineSourceText, useI18n } from "@/lib/i18n";

export interface GlossaryTerm {
  id: string;
  project_id: string | null;
  project_name: string | null;
  parent_id: string | null;
  term: string;
  definition: string | null;
  owner_id: string | null;
  status: string;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export const STATUS_LABELS: Record<string, LocalizedText> = {
  approved: defineText("Approved"),
  proposed: defineText("Needs review"),
  deprecated: defineText("Deprecated"),
};

export function TermRow({
  term,
  parent,
  childCount,
  detailsOpen,
  onToggleDetails,
  onTransition,
  onDelete,
}: {
  term: GlossaryTerm;
  parent?: GlossaryTerm;
  childCount: number;
  detailsOpen: boolean;
  onToggleDetails: () => void;
  onTransition: (term: GlossaryTerm, status: string) => void;
  onDelete: (term: GlossaryTerm) => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="rounded border border-border bg-background"
      data-testid={`gl-row-${term.id}`}
    >
      <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-2 px-2 py-2 lg:grid-cols-[minmax(0,1fr)_9rem_8rem_auto]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-medium text-foreground">{term.term}</span>
            <StatusBadge status={term.status} />
            {parent && (
              <span className="inline-flex items-center gap-1 rounded border border-border bg-muted px-1.5 py-0.5 text-caption text-muted-foreground">
                <IconHierarchy2 className="h-3 w-3" />
                {parent.term}
              </span>
            )}
          </div>
          <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">
            {term.definition || i18nT("No definition yet.")}
          </p>
        </div>

        <div className="hidden text-xs lg:block">
          <div className="text-muted-foreground">{i18nT("Scope")}</div>
          <div className="truncate text-foreground">
            {term.project_name ??
              (term.project_id ? i18nT("Project scoped") : i18nT("Global"))}
          </div>
        </div>

        <div className="hidden text-xs lg:block">
          <div className="text-muted-foreground">{i18nT("Usage")}</div>
          <div
            className={cn(
              "font-medium",
              term.usage_count === 0 && "text-amber-600",
            )}
          >
            {i18nT("{count, plural, one {# asset} other {# assets}}", {
              count: term.usage_count,
            })}
          </div>
        </div>

        <div className="flex items-center justify-end gap-1">
          <LifecycleActions term={term} onTransition={onTransition} />
          <CompactIconButton
            label={detailsOpen ? defineSourceText("Hide term details") : defineSourceText("Show term details")}
            onClick={onToggleDetails}
            variant={detailsOpen ? "secondary" : "ghost"}
          >
            <IconCircleDashed className="h-4 w-4" />
          </CompactIconButton>
          <CompactIconButton label={defineSourceText("Delete term")} onClick={() => onDelete(term)}>
            <IconTrash className="h-4 w-4" />
          </CompactIconButton>
        </div>
      </div>

      {detailsOpen && (
        <div className="border-t border-border bg-muted/20 px-2 py-2 text-xs">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <Detail label={defineSourceText("Hierarchy")}>
              {parent
                ? i18nT("Child of {value0}", { value0: parent.term })
                : i18nT("Root term")}
              {childCount > 0
                ? i18nT(
                    "· {count, plural, one {# child term} other {# child terms}}",
                    { count: childCount },
                  )
                : ""}
            </Detail>
            <Detail label={defineSourceText("Scope")}>
              {term.project_name ??
                (term.project_id ? i18nT("Project scoped") : i18nT("Global"))}
            </Detail>
            <Detail label={defineSourceText("Updated")}>
              <span title={formatDateTime(term.updated_at)}>
                {formatRelativeAge(term.updated_at)}
              </span>
            </Detail>
            <Detail label={defineSourceText("Technical ID")}>
              <span className="font-mono text-caption">{term.id}</span>
            </Detail>
          </div>
        </div>
      )}
    </div>
  );
}

function LifecycleActions({
  term,
  onTransition,
}: {
  term: GlossaryTerm;
  onTransition: (term: GlossaryTerm, status: string) => void;
}) {
  if (term.status === "proposed") {
    return (
      <>
        <CompactIconButton
          label={defineSourceText("Approve term")}
          onClick={() => onTransition(term, "approved")}
        >
          <IconCheck className="h-4 w-4" />
        </CompactIconButton>
        <CompactIconButton
          label={defineSourceText("Reject term")}
          onClick={() => onTransition(term, "deprecated")}
        >
          <IconX className="h-4 w-4" />
        </CompactIconButton>
      </>
    );
  }
  if (term.status === "approved") {
    return (
      <CompactIconButton
        label={defineSourceText("Deprecate term")}
        onClick={() => onTransition(term, "deprecated")}
      >
        <IconAlertTriangle className="h-4 w-4" />
      </CompactIconButton>
    );
  }
  if (term.status === "deprecated") {
    return (
      <CompactIconButton
        label={defineSourceText("Reinstate term")}
        onClick={() => onTransition(term, "approved")}
      >
        <IconRotateClockwise className="h-4 w-4" />
      </CompactIconButton>
    );
  }
  return null;
}

function StatusBadge({ status }: { status: string }) {
  const { t: i18nT } = useI18n();
  const label = STATUS_LABELS[status] ?? status;
  const className =
    status === "approved"
      ? "border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/40 dark:bg-emerald-500/10 dark:text-emerald-300"
      : status === "proposed"
        ? "border-amber-300 bg-amber-50 text-amber-700 dark:border-amber-500/50 dark:bg-amber-500/10 dark:text-amber-300"
        : "border-border bg-muted text-muted-foreground";
  return (
    <span
      className={cn(
        "rounded border px-1.5 py-0.5 text-caption font-medium",
        className,
      )}
    >
      {i18nT(label)}
    </span>
  );
}

export function SummaryTile({
  label,
  value,
}: {
  label: string;
  value: number;
  tone: "good" | "warn" | "neutral";
}) {
  return <AdminMetricTile label={label} value={formatNumber(value)} />;
}

export function LabeledInput({
  label,
  children,
  className,
}: {
  label: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <label className={className}>
      <div className="text-caption text-muted-foreground">
        {label}
      </div>
      {children}
    </label>
  );
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <div className="text-caption text-muted-foreground">
        {label}
      </div>
      <div className="mt-0.5 min-w-0 break-words text-foreground">
        {children}
      </div>
    </div>
  );
}
