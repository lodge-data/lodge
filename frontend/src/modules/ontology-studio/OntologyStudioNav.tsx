import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import {
  IconActivity,
  IconBolt,
  IconBooks,
  IconChecklist,
  IconLayoutDashboard,
  IconListCheck,
  IconScale,
  IconLoader2,
  IconDatabase,
  IconRoute,
  IconTopologyStar3,
} from "@tabler/icons-react";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  activeWorkMatchesTab,
  activeWorkStatusLabel,
  type ActiveWorkEntry,
} from "@/hooks/useProjectActiveWork";
import { NavItem } from "@/components/ui/nav-item";
import { Pill } from "@/components/ui/pill";
import { ActiveBranchesPill } from "@/modules/branches/ActiveBranchesPill";
import { ONTOLOGY_COLLAB_KINDS } from "@/modules/branches/branchCollabSummary";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  MODE_SECTIONS,
  STUDIO_MODES,
  type StudioSection,
  type StudioMode,
  type CurationCounts,
} from "./api";
import { compactCount } from "./uiHelpers";

// Every section must carry a nav label + icon; typing this as a total Record
// makes adding a section a compile error until the shell gives it both. Render
// order follows STUDIO_SECTIONS.
const SECTION_META: Record<
  StudioSection,
  { label: LocalizedText; Icon: typeof IconLayoutDashboard }
> = {
  overview: { label: defineText("Overview"), Icon: IconLayoutDashboard },
  runtime: { label: defineText("Data"), Icon: IconDatabase },
  schema: { label: defineText("Blueprint"), Icon: IconTopologyStar3 },
  actions: { label: defineText("Actions"), Icon: IconBolt },
  automations: { label: defineText("Automations"), Icon: IconRoute },
  validation: { label: defineText("Check for problems"), Icon: IconChecklist },
  extraction: { label: defineText("Pull from files"), Icon: IconActivity },
  curation: { label: defineText("Review"), Icon: IconListCheck },
  resolution: { label: defineText("Duplicates"), Icon: IconScale },
  library: { label: defineText("Backups & import"), Icon: IconBooks },
};

const MODE_LABELS: Record<StudioMode, LocalizedText> = {
  explore: defineText("Explore"),
  operate: defineText("Operate"),
  build: defineText("Design"),
};

const WORK_SECTIONS: Record<string, StudioSection> = {
  ontology_resolution: "resolution",
  ontology_extraction: "extraction",
  ontology_projection: "extraction",
  ontology_operation: "runtime",
};

function isExecuting(item: ActiveWorkEntry) {
  return ["running", "executing", "provisioning"].includes(item.status);
}

function needsReview(item: ActiveWorkEntry) {
  return [
    "awaiting_approval",
    "pending_approval",
    "pending_output_review",
  ].includes(item.status);
}

/** Outline that marks a mode or section with active work in it. */
const ACTIVE_WORK_RING = "bg-selection-fill ring-1 ring-inset ring-selection-border-strong";

function RunningIcon({ className }: { className?: string }) {
  return (
    <IconLoader2
      aria-hidden
      className={cn(className, "animate-spin text-primary")}
    />
  );
}

function WorkTooltip({
  description,
  children,
}: {
  description: string;
  children: ReactElement;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!description) setOpen(false);
  }, [description]);
  return (
    <Tooltip
      open={Boolean(description) && open}
      onOpenChange={(next) => setOpen(Boolean(description) && next)}
    >
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent className="max-h-64 max-w-sm overflow-y-auto">
        {description}
      </TooltipContent>
    </Tooltip>
  );
}

export function OntologyStudioNav({
  mode,
  section,
  workspaceId,
  activeWork,
  pendingApprovalCount,
  curationCounts,
  validationErrors,
  onMode,
  onNavigate,
  children,
  actions,
}: {
  mode: StudioMode;
  section: StudioSection;
  workspaceId: string;
  activeWork: ActiveWorkEntry[];
  pendingApprovalCount: number;
  curationCounts: CurationCounts | null;
  validationErrors: number;
  onMode: (mode: StudioMode) => void;
  onNavigate: (section: StudioSection) => void;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const workBySection = new Map<StudioSection, ActiveWorkEntry[]>();
  for (const item of activeWork) {
    const owner = WORK_SECTIONS[item.kind];
    if (!owner || !activeWorkMatchesTab(item, "ontology", workspaceId))
      continue;
    const work = workBySection.get(owner) ?? [];
    work.push(item);
    workBySection.set(owner, work);
  }
  const workFor = (key: StudioSection) => workBySection.get(key) ?? [];
  const summary = (items: ActiveWorkEntry[]) =>
    items
      .map(
        (item) =>
          `${i18nT(item.status === "approved" ? "Ready to run" : activeWorkStatusLabel(item.status))}: ${item.label}`,
      )
      .join(" · ");
  const curationTotal =
    (curationCounts?.facts_pending ?? 0) +
    (curationCounts?.unbound_groups ?? 0) +
    (curationCounts?.extractions_pending ?? 0);
  return (
    <>
      <div
        data-tour="data-map-modes"
        className="flex h-9 shrink-0 items-center gap-1 border-b border-border bg-background px-2"
      >
        {STUDIO_MODES.map((key) => {
          const work = MODE_SECTIONS[key].flatMap(workFor);
          const running = work.some(isExecuting);
          const description = summary(work);
          const label = i18nT(MODE_LABELS[key]);
          return (
            <WorkTooltip key={key} description={description}>
              <button
                type="button"
                onClick={() => onMode(key)}
                aria-pressed={mode === key}
                aria-label={description ? `${label} · ${description}` : label}
                className={cn(
                  "inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-3 text-meta transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                  mode === key
                    ? "bg-surface-selected font-semibold text-foreground"
                    : "font-medium text-muted-foreground hover:bg-surface-hover hover:text-foreground",
                  work.length && ACTIVE_WORK_RING,
                )}
              >
                {label}
                {running ? (
                  <IconLoader2
                    aria-hidden
                    className="h-3 w-3 animate-spin text-primary"
                  />
                ) : null}
                {key === "operate" && pendingApprovalCount > 0 ? (
                  <Pill tone="warn">{compactCount(pendingApprovalCount)}</Pill>
                ) : null}
              </button>
            </WorkTooltip>
          );
        })}
        <div className="ml-auto flex min-w-0 max-w-[60%] items-center gap-2 self-center overflow-x-auto [&>*]:shrink-0">
          <ActiveBranchesPill resourceKinds={ONTOLOGY_COLLAB_KINDS} />
          {actions}
        </div>
      </div>
      <div className="flex min-h-0 flex-1">
        {mode !== "explore" && (
          <nav
            aria-label={i18nT("Data Map sections")}
            className="flex w-40 shrink-0 flex-col gap-0.5 border-r border-border p-2"
          >
            {MODE_SECTIONS[mode].map((key) => {
              const { label, Icon } = SECTION_META[key];
              const work = workFor(key);
              const description = summary(work);
              const running = work.some(isExecuting);
              const review = work.some(needsReview);
              const badge =
                key === "resolution"
                  ? curationCounts?.duplicates_pending
                  : key === "curation"
                    ? curationTotal
                    : key === "validation"
                      ? validationErrors
                      : null;
              return (
                <WorkTooltip key={key} description={description}>
                  <NavItem
                    density="compact"
                    onClick={() => onNavigate(key)}
                    active={key === section}
                    ariaLabel={
                      description
                        ? `${i18nT(label)} · ${description}`
                        : i18nT(label)
                    }
                    icon={running ? RunningIcon : Icon}
                    label={i18nT(label)}
                    className={cn(work.length && ACTIVE_WORK_RING)}
                    trailing={
                      work.length || badge ? (
                        <Pill
                          tone={
                            review
                              ? "warn"
                              : key === "validation"
                                ? "danger"
                                : "neutral"
                          }
                        >
                          {compactCount(badge || work.length)}
                        </Pill>
                      ) : null
                    }
                  />
                </WorkTooltip>
              );
            })}
          </nav>
        )}
        {children}
      </div>
    </>
  );
}
