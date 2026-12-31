/**
 * Guided setup: five steps from "what do you want to do" to a live app and a
 * team. The person or their AI completes the data and app steps; the AI asks
 * for human decisions through cards shown at the top of this page. The Data
 * Map is not a step: it unlocks once data is in and organized.
 */

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  IconArrowRight,
  IconCheck,
  IconChevronDown,
} from "@tabler/icons-react";

import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { ErrorNote } from "@/components/ui/section";
import { Skeleton } from "@/components/ui/skeleton";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { useOpenProjectStudio } from "@/modules/ontology-studio/useOpenProjectStudio";
import { AgentStep } from "@/modules/setup/AgentStep";
import type { AgentChoice, SetupStep, SetupStepKey } from "@/modules/setup/api";
import { DataStep } from "@/modules/setup/DataStep";
import { DecisionInbox } from "@/modules/setup/DecisionInbox";
import { GoalStep } from "@/modules/setup/GoalStep";
import { seatsRemaining } from "@/modules/setup/inviteMember";
import {
  AGENT_CHOICE_LABELS,
  doneCount,
  STEP_HINTS,
  STEP_TITLES,
} from "@/modules/setup/setupModel";
import { TeamStep } from "@/modules/setup/TeamStep";
import { useProjectSetup } from "@/modules/setup/useProjectSetup";
import { HiddenRecordsCard } from "@/modules/admin/dataAccess/HiddenRecordsCard";
import { UnapprovedChangesCard } from "@/modules/viewAs/UnapprovedChangesCard";

function StepRow({
  index,
  step,
  open,
  onToggle,
  children,
}: {
  index: number;
  step: SetupStep;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  const { t: i18nT } = useI18n();
  const done = step.status === "done";
  // A finished step says what was done. One still to do says what it asks for.
  const detailText = done && step.detail
    ? step.key === "agent" && step.detail in AGENT_CHOICE_LABELS
      ? i18nT(AGENT_CHOICE_LABELS[step.detail as AgentChoice])
      : step.detail
    : null;

  return (
    <li
      data-testid={`setup-step-${step.key}`}
      data-status={step.status}
      className={cn("min-w-0", open && "bg-surface-sunken/60")}
    >
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="group flex w-full min-w-0 items-center gap-3 px-4 py-3 text-left transition-colors hover:bg-surface-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      >
        <span
          aria-hidden
          className={cn(
            "grid size-6 shrink-0 place-items-center rounded-full text-label font-medium tabular-nums",
            done
              ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-400"
              : open
                ? "bg-foreground text-background"
                : "border border-border bg-background text-muted-foreground",
          )}
        >
          {done ? <IconCheck size={13} stroke={2.5} /> : index + 1}
        </span>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span
            className={cn(
              "text-meta font-medium",
              done ? "text-muted-foreground" : "text-foreground",
            )}
          >
            {i18nT(STEP_TITLES[step.key])}
          </span>
          <span className="line-clamp-2 min-w-0 break-words text-label text-muted-foreground">
            {detailText ?? i18nT(STEP_HINTS[step.key])}
          </span>
        </span>
        {done ? <Pill tone="good">{i18nT("Done")}</Pill> : null}
        <IconChevronDown
          aria-hidden
          size={15}
          className={cn(
            "shrink-0 text-muted-foreground transition-transform duration-150 group-hover:text-foreground",
            open && "rotate-180",
          )}
        />
      </button>
      {open ? <div className="min-w-0 pb-4 pl-13 pr-4">{children}</div> : null}
    </li>
  );
}

function SetupProgress({
  completed,
  total,
  complete,
}: {
  completed: number;
  total: number;
  complete: boolean;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div
      className="flex shrink-0 flex-col items-end gap-1.5"
      data-testid="setup-progress"
    >
      <span className="text-label text-muted-foreground tabular-nums">
        {complete
          ? i18nT("Setup checklist complete")
          : i18nT("{value0} of {value1} done", {
              value0: completed,
              value1: total,
            })}
      </span>
      <span aria-hidden className="flex gap-1">
        {Array.from({ length: total }, (_, index) => (
          <span
            key={index}
            className={cn(
              "h-1.5 w-6 rounded-full transition-colors duration-200",
              index < completed ? "bg-emerald-500" : "bg-foreground/10",
            )}
          />
        ))}
      </span>
    </div>
  );
}

function SetupSkeleton() {
  const { t: i18nT } = useI18n();
  return (
    <div
      role="status"
      aria-label={i18nT("Loading setup")}
      className="flex flex-col gap-2"
    >
      {[0, 1, 2, 3, 4].map((index) => (
        <Skeleton key={index} className="h-14 w-full rounded-lg" />
      ))}
    </div>
  );
}

export function ProjectSetupPage() {
  const { t: i18nT } = useI18n();
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const { activeProjectId, activeProject } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId;
  const [searchParams] = useSearchParams();
  const focusId = searchParams.get("request");
  const { setup, error, apply, refresh } = useProjectSetup(projectId);
  const [openKey, setOpenKey] = useState<SetupStepKey | null>(null);
  const [chosenInitial, setChosenInitial] = useState(false);
  const openDataMap = useOpenProjectStudio(projectId ?? undefined);

  // Open the first unfinished step once, so the page starts on the next job.
  useEffect(() => {
    setChosenInitial(false);
    setOpenKey(null);
  }, [projectId]);
  useEffect(() => {
    if (!setup || chosenInitial) return;
    setChosenInitial(true);
    setOpenKey(setup.steps.find((step) => step.status === "todo")?.key ?? null);
  }, [setup, chosenInitial]);

  const toggle = useCallback(
    (key: SetupStepKey) => setOpenKey((current) => (current === key ? null : key)),
    [],
  );

  if (!projectId) return null;
  const base = `/projects/${projectId}`;
  const seatsLeft = setup
    ? seatsRemaining(setup.seats_used, setup.seats_limit)
    : null;
  const completed = setup ? doneCount(setup.steps) : 0;
  const total = setup ? setup.steps.length : 5;

  function body(step: SetupStep) {
    if (!setup || !projectId) return null;
    switch (step.key) {
      case "goal":
        return (
          <GoalStep
            projectId={projectId}
            setup={setup}
            onSaved={(next) => {
              apply(next);
              // move straight on to the next unfinished step
              setOpenKey(
                next.steps.find((item) => item.status === "todo")?.key ?? null,
              );
            }}
          />
        );
      case "agent":
        return (
          <AgentStep
            projectId={projectId}
            projectName={activeProject?.name ?? i18nT("this project")}
            canRecordChoice={
              activeProject?.effective_capabilities?.includes(
                "agent.engagement.manage",
              ) ?? false
            }
            setup={setup}
            onSaved={apply}
          />
        );
      case "data":
        return <DataStep projectId={projectId} step={step} />;
      case "first_app":
        return (
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <Button size="sm" className="rounded-md" asChild>
              <Link to={`${base}/start`}>{i18nT("Start from an app")}</Link>
            </Button>
            <Button size="sm" variant="outline" className="rounded-md" asChild>
              <Link to={`${base}/workspace`}>{i18nT("See your apps")}</Link>
            </Button>
          </div>
        );
      case "team":
        return (
          <TeamStep projectId={projectId} setup={setup} onInvited={refresh} />
        );
    }
  }

  return (
    <div className="h-full min-h-0 overflow-y-auto">
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-5 px-6 pb-10 pt-8">
        <header className="flex min-w-0 flex-wrap items-end justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-1">
            <h1 className="text-heading font-semibold tracking-[-0.01em]">
              {i18nT("Set up your project")}
            </h1>
            <p className="max-w-xl break-words text-meta text-muted-foreground">
              {i18nT(
                "Five short steps from your first goal to an app your team uses. Do them in any order.",
              )}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-4">
            <Button size="sm" className="rounded-md text-xs" asChild>
              <Link to={`${base}/welcome`} state={{ from: `${base}/setup` }}>
                {i18nT("Walk me through it")}
              </Link>
            </Button>
            {setup?.data_map_ready ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid="setup-data-map-unlocked"
                onClick={() => openDataMap()}
                className="rounded-md text-xs"
              >
                {i18nT("Open the Data Map")}
                <IconArrowRight size={13} />
              </Button>
            ) : null}
            {setup ? (
              <SetupProgress
                completed={completed}
                total={total}
                complete={setup.complete}
              />
            ) : null}
          </div>
        </header>

        <HiddenRecordsCard projectId={projectId} mode="link" />
        <UnapprovedChangesCard
          projectId={projectId}
          count={setup?.unapproved_access_changes ?? 0}
        />

        <DecisionInbox
          projectId={projectId}
          focusId={focusId}
          seatsLeft={seatsLeft}
          onChanged={refresh}
        />

        {error ? (
          <ErrorNote
            action={
              <Button
                size="sm"
                variant="outline"
                onClick={refresh}
                className="rounded-md"
              >
                {i18nT("Try again")}
              </Button>
            }
          >
            {setup ? i18nT("Unable to update setup. Try again.") : error}
          </ErrorNote>
        ) : null}

        {!setup && !error ? <SetupSkeleton /> : null}

        {setup ? (
          <ol
            className="m-0 list-none divide-y divide-border/70 overflow-hidden rounded-xl border border-border bg-card p-0 shadow-xs"
            aria-label={i18nT("Setup steps")}
          >
            {setup.steps.map((step, index) => (
              <StepRow
                key={step.key}
                index={index}
                step={step}
                open={openKey === step.key}
                onToggle={() => toggle(step.key)}
              >
                {body(step)}
              </StepRow>
            ))}
          </ol>
        ) : null}
      </div>
    </div>
  );
}
