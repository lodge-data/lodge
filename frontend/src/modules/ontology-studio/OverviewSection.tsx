import { useCallback, useEffect, useState } from "react";
import { IconArrowRight } from "@tabler/icons-react";
import {
  fetchEntityTypes,
  isExtractionBatchLive,
  listRelationshipTypes,
  type EntityType,
  type RelationshipTypeRead,
  type StudioSection,
  type StudioSectionProps,
} from "./api";
import { loadMergeProposalCount } from "./schemaApi";
import { ErrorNote, StatusChip, type StatusTone } from "./ui";
import { compactCount, lifecycleTone } from "./uiHelpers";
import { defineSourceText, useI18n, getActiveLocale } from "@/lib/i18n";

// The overview is the ontology's pipeline pulse: the same left-to-right
// dataflow the platform actually runs (documents -> extraction -> graph ->
// resolution -> curation), each stage carrying its live number and linking to
// the section that operates it. Below the strip sit the vocabulary and
// structural-validation summaries, both click-through to their sections.

interface StageCard {
  key: string;
  section: StudioSection;
  tab?: string;
  label: string;
  value: string;
  detail: string;
  live?: boolean;
  alert?: boolean;
}

function formatCount(value: number | null | undefined): string {
  if (value === null || value === undefined) return "–";
  return value.toLocaleString(getActiveLocale());
}

export function OverviewSection({
  projectId,
  refreshToken,
  onNavigate,
  shared,
}: StudioSectionProps) {
  const { t: i18nT } = useI18n();
  // Live status, validation, and curation counts come from the shell's poll
  // (threaded through `shared`) so the overview does not re-fetch them on first
  // paint. The vocabulary counts below are the overview's own, so it fetches
  // entity and relationship types itself.
  const { status, validation, curationCounts: curation } = shared;
  const [entityTypes, setEntityTypes] = useState<EntityType[] | null>(null);
  const [relationshipTypes, setRelationshipTypes] = useState<
    RelationshipTypeRead[] | null
  >(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Suggested property-value merges trail in (the proposal scan aggregates
  // the whole typed-value table); the KPI shows a placeholder until then.
  const [mergeSuggestions, setMergeSuggestions] = useState<number | null>(null);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const results = await Promise.allSettled([
          fetchEntityTypes(projectId, signal),
          listRelationshipTypes({ projectId, includeDeprecated: true }),
        ] as const);
        if (signal?.aborted) return;
        const [typesRes, relsRes] = results;
        if (typesRes.status === "fulfilled") setEntityTypes(typesRes.value);
        if (relsRes.status === "fulfilled") setRelationshipTypes(relsRes.value);
        if (results.every((result) => result.status === "rejected")) {
          setError(defineSourceText("Unable to load the Data Map overview"));
        }
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [projectId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    void loadMergeProposalCount(projectId, controller.signal)
      .then((count) => setMergeSuggestions(count))
      .catch(() => undefined);
    return () => controller.abort();
  }, [load, projectId, refreshToken]);

  const funnel = status?.funnel ?? null;
  const batch = status?.batch ?? null;
  const batchLive = batch ? isExtractionBatchLive(batch.status) : false;
  const curationBacklog = curation
    ? curation.facts_pending +
      curation.duplicates_pending +
      curation.unbound_groups +
      curation.extractions_pending
    : null;

  const stages: StageCard[] = [
    {
      key: "documents",
      section: "extraction",
      tab: "sources",
      label: i18nT("Documents"),
      value: formatCount(funnel?.documents),
      detail: i18nT("available to pull from files"),
    },
    {
      key: "extraction",
      section: "extraction",
      label: i18nT("Pull from files"),
      value: batch ? batch.status : "idle",
      detail: funnel
        ? i18nT("Items read: {count}", {
            count: formatCount(funnel.records_parsed),
          })
        : i18nT("no funnel data yet"),
      live: batchLive,
    },
    {
      key: "graph",
      section: "extraction",
      tab: "entities",
      label: i18nT("Last built network"),
      value: formatCount(status?.graph.entities),
      detail:
        status?.graph.relationships == null
          ? i18nT("Network not built yet")
          : i18nT("Links: {count}", {
              count: formatCount(status.graph.relationships),
            }),
    },
    {
      key: "resolution",
      section: "resolution",
      label: i18nT("Duplicates"),
      value: curation ? formatCount(curation.duplicates_pending) : "–",
      detail: i18nT("Possible duplicates to check"),
      alert: (curation?.duplicates_pending ?? 0) > 0,
    },
    {
      key: "curation",
      section: "curation",
      label: i18nT("Review"),
      value: formatCount(curationBacklog),
      detail: i18nT("items in queues"),
      alert: (curationBacklog ?? 0) > 0,
    },
  ];

  const activeEntityTypes =
    entityTypes?.filter((row) => row.deprecated_at === null) ?? null;
  const worldCount =
    activeEntityTypes?.filter((row) => row.stratum === "world").length ?? null;
  const operationalCount =
    activeEntityTypes && worldCount !== null
      ? activeEntityTypes.length - worldCount
      : null;
  const activeRelationships =
    relationshipTypes?.filter((row) => row.deprecated_at === null).length ??
    null;
  const validationErrors = validation?.counts?.errors ?? 0;
  const validationWarnings = validation?.counts?.warnings ?? 0;

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto p-4">
      {error ? <ErrorNote message={error} /> : null}

      <section aria-label={i18nT("Pipeline")}>
        <h3 className="mb-2 text-label font-medium text-muted-foreground">
          {i18nT("Pipeline")}
        </h3>
        <div className="flex flex-wrap items-stretch gap-1.5">
          {stages.map((stage, index) => (
            <div key={stage.key} className="flex items-stretch gap-1.5">
              <button
                type="button"
                onClick={() =>
                  onNavigate(
                    stage.section,
                    stage.tab ? { tab: stage.tab } : undefined,
                  )
                }
                className={`flex w-44 flex-col rounded-md border px-3 py-2.5 text-left transition-colors hover:border-foreground/30 ${
                  stage.alert
                    ? "border-amber-500/40 bg-amber-500/5"
                    : "border-border bg-background"
                }`}
              >
                <span className="text-label font-medium text-muted-foreground">
                  {stage.label}
                </span>
                {stage.key === "extraction" ? (
                  <span className="mt-1.5">
                    <StatusChip
                      tone={batch ? lifecycleTone(stage.value) : "neutral"}
                      spinning={stage.live}
                    >
                      {stage.value}
                    </StatusChip>
                  </span>
                ) : (
                  <span className="mt-1 text-xl font-semibold tabular-nums">
                    {stage.value}
                  </span>
                )}
                <span className="mt-1 truncate text-xs text-muted-foreground">
                  {stage.detail}
                </span>
              </button>
              {index < stages.length - 1 ? (
                <IconArrowRight className="my-auto h-4 w-4 shrink-0 text-muted-foreground/40" />
              ) : null}
            </div>
          ))}
        </div>
      </section>

      <section aria-label={i18nT("Needs attention")} className="mt-6">
        <h3 className="mb-2 text-label font-medium text-muted-foreground">
          {i18nT("Needs attention")}
          <span className="ml-2 normal-case tracking-normal text-muted-foreground/70">
            {i18nT("open any queue, or ask the agent to work through it")}
          </span>
        </h3>
        {curation || validation || mergeSuggestions !== null ? (
          <div className="flex flex-wrap gap-1.5">
            {(
              [
                {
                  key: i18nT("validation"),
                  label: i18nT("Problems"),
                  count: validation?.counts?.errors ?? null,
                  section: i18nT("validation") as StudioSection,
                  tab: undefined,
                },
                {
                  key: "extracted",
                  label: i18nT("Files to review"),
                  count: curation?.extractions_pending ?? null,
                  section: "curation" as StudioSection,
                  tab: "extracted",
                },
                {
                  key: i18nT("facts"),
                  label: i18nT("Facts to review"),
                  count: curation?.facts_pending ?? null,
                  section: i18nT("curation") as StudioSection,
                  tab: i18nT("facts"),
                },
                {
                  key: i18nT("duplicates"),
                  label: i18nT("Possible duplicates to check"),
                  count: curation?.duplicates_pending ?? null,
                  section: "resolution" as StudioSection,
                  tab: undefined,
                },
                {
                  key: i18nT("unbound"),
                  label: i18nT("New kinds found in your files"),
                  count: curation?.unbound_groups ?? null,
                  section: i18nT("curation") as StudioSection,
                  tab: i18nT("unbound"),
                },
                {
                  key: i18nT("merges"),
                  label: i18nT("Details that may be the same"),
                  count: mergeSuggestions,
                  section: i18nT("schema") as StudioSection,
                  tab: i18nT("properties"),
                },
              ] as const
            ).map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() =>
                  onNavigate(
                    item.section,
                    item.tab ? { tab: item.tab } : undefined,
                  )
                }
                className={`flex items-baseline gap-2 rounded-md border px-3 py-2 text-left transition-colors hover:border-foreground/30 ${
                  (item.count ?? 0) > 0
                    ? "border-amber-500/40 bg-amber-500/5"
                    : "border-border bg-background"
                }`}
              >
                <span className="text-lg font-semibold tabular-nums">
                  {item.count === null ? "…" : compactCount(item.count)}
                </span>
                <span className="text-xs text-muted-foreground">
                  {item.label}
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="flex gap-1.5" aria-hidden>
            {Array.from({ length: 5 }, (_, index) => (
              <div
                key={index}
                className="h-10 w-44 animate-pulse rounded-md bg-muted/60"
                style={{ animationDelay: `${index * 80}ms` }}
              />
            ))}
          </div>
        )}
      </section>

      <section
        aria-label={i18nT("Summary")}
        className="mt-6 grid gap-3 sm:grid-cols-2"
      >
        <button
          type="button"
          onClick={() => onNavigate("schema")}
          className="rounded-md border border-border bg-background px-4 py-3 text-left transition-colors hover:border-foreground/30"
        >
          <h3 className="text-label font-medium text-muted-foreground">
            {i18nT("Kinds and links")}
          </h3>
          <div className="mt-2.5 flex items-baseline gap-5">
            <SummaryStat
              value={formatCount(worldCount)}
              label={defineSourceText("Real-world kinds")}
            />
            <SummaryStat
              value={formatCount(operationalCount)}
              label={defineSourceText("Work kinds")}
            />
            <SummaryStat
              value={formatCount(activeRelationships)}
              label={defineSourceText("link kinds")}
            />
          </div>
        </button>

        <button
          type="button"
          onClick={() => onNavigate("validation")}
          className={`rounded-md border px-4 py-3 text-left transition-colors hover:border-foreground/30 ${
            validation && !validation.ok
              ? "border-red-500/40 bg-red-500/5"
              : "border-border bg-background"
          }`}
        >
          <div className="flex items-center justify-between">
            <h3 className="text-label font-medium text-muted-foreground">
              {i18nT("Problems")}
            </h3>
            {validation ? (
              <StatusChip
                tone={validationTone(validation.ok, validationWarnings)}
              >
                {validation.ok
                  ? validationWarnings
                    ? i18nT(
                        "{count, plural, one {# warning} other {# warnings}}",
                        { count: validationWarnings },
                      )
                    : i18nT("Sound")
                  : i18nT("{count, plural, one {# error} other {# errors}}", {
                      count: validationErrors,
                    })}
              </StatusChip>
            ) : null}
          </div>
          <p className="mt-2.5 text-xs text-muted-foreground">
            {validation
              ? validation.ok
                ? validationWarnings
                  ? i18nT("Structurally valid, with warnings to review below.")
                  : i18nT(
                      "Parent DAG, endpoints, and operations all check out.",
                    )
                : i18nT(
                    "{count, plural, one {# warning} other {# warnings}} · checked {time}",
                    {
                      count: validationWarnings,
                      time: new Date(
                        validation.generated_at,
                      ).toLocaleTimeString(getActiveLocale()),
                    },
                  )
              : loading
                ? i18nT("Checking…")
                : i18nT("No report yet")}
          </p>
        </button>
      </section>
    </div>
  );
}

function SummaryStat({ value, label }: { value: string; label: string }) {
  return (
    <div>
      <div className="text-xl font-semibold tabular-nums">{value}</div>
      <div className="text-xs text-muted-foreground">{label}</div>
    </div>
  );
}

function validationTone(ok: boolean, warnings: number): StatusTone {
  if (!ok) return "danger";
  return warnings > 0 ? "warning" : "success";
}
