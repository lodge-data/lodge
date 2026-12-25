import { Skeleton } from "@/components/ui/skeleton";
import { getActiveLocale, useI18n } from "@/lib/i18n";
import { formatNumber } from "@/lib/format";

import type { EntityBrief } from "./entity-types";
import { humanize } from "./entityDetailFacts";
import { TrendChart } from "./TrendChart.tsx";
import type { NodeSummaryBriefReadState } from "./useNodeSummaryBriefRead";

/** Rows each section shows on the card; the read carries more. */
const GROUP_ROWS = 3;
const ACTIVE_ROWS = 3;
const SIGNAL_ROWS = 3;

const DATE_FORMAT = { dateStyle: "medium" } as const;

type ScoreBand = NonNullable<EntityBrief["score"]>["band"];

const BAND_CLASS: Record<ScoreBand, string> = {
  low: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  elevated: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  high: "bg-orange-500/15 text-orange-700 dark:text-orange-300",
  severe: "bg-red-500/15 text-red-700 dark:text-red-300",
};

/**
 * The entity brief on the summary card: what this touches, what is active
 * around it right now, the latest things naming it, and a score made of
 * named parts. It stands where the raw connections list stood: the same
 * edges, grouped and read against the clock instead of listed.
 */
export function NodeSummaryBrief({state, onNavigate}: {
  state: NodeSummaryBriefReadState;
  onNavigate?: (nodeId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  if (state.status === "loading") {
    return <NodeSummaryBriefSkeleton label={i18nT("Loading brief…")} />;
  }
  if (state.status === "error") {
    return (
      <div className="mt-2 text-caption text-muted-foreground" data-testid="node-summary-brief-error">
        {i18nT("Brief unavailable")}
      </div>
    );
  }
  return <NodeSummaryBriefBody brief={state.brief} onNavigate={onNavigate} />;
}

/** The brief at the size it will be, so the card does not grow as it lands:
 *  a score line, then the three sections at their usual row counts. */
function NodeSummaryBriefSkeleton({ label }: { label: string }) {
  const section = (rows: number, key: string) => (
    <div key={key} className="mt-2 border-t border-border pt-2">
      <div className="mb-1 flex h-[15px] items-center">
        <Skeleton className="h-2 w-16" />
      </div>
      <div className="space-y-0.5">
        {Array.from({ length: rows }, (_, row) => (
          <div key={row} className="flex h-5 items-center gap-2 px-1">
            <Skeleton className="h-2.5 flex-1" />
            <Skeleton className="h-2 w-[30%]" />
          </div>
        ))}
      </div>
    </div>
  );
  return (
    <div role="status" aria-label={label} data-testid="node-summary-brief-skeleton">
      <div className="mt-2 flex h-5 items-center gap-2">
        <Skeleton className="h-4 w-20 rounded-full" />
        <Skeleton className="h-2.5 w-24" />
      </div>
      {section(GROUP_ROWS, "touches")}
      {section(ACTIVE_ROWS, "now")}
      {section(SIGNAL_ROWS, "signals")}
    </div>
  );
}

/** A week of recorded scores as a chart, and the change across it. The line
 *  says the shape; the number says the size; neither is drawn from a single
 *  point, which is a dot pretending to be a direction. Up is drawn red: a
 *  rising score means more going on around the entity, not good news. */
function TrendMark({ trend }: { trend: NonNullable<EntityBrief["trend"]> }) {
  const { t: i18nT } = useI18n();
  if (trend.points.length < 2 || trend.delta === null) return null;
  const points = trend.points.map((point) => ({ t: Date.parse(point.at), v: point.value }));
  const rising = trend.delta > 0;
  const flat = trend.delta === 0;
  const deltaText = flat ? "±0" : `${rising ? "+" : "−"}${formatNumber(Math.abs(trend.delta))}`;
  return (
    <div className="mt-1.5" data-testid="node-summary-brief-trend">
      <div className="mb-1 flex items-baseline justify-between text-caption">
        <span className="text-muted-foreground">
          {i18nT("{value0} recorded scores over {value1} days", {
            value0: formatNumber(trend.points.length),
            value1: formatNumber(trend.days),
          })}
        </span>
        <span
          className={`font-mono font-medium ${flat ? "text-muted-foreground" : rising ? "text-red-600 dark:text-red-400" : "text-emerald-600 dark:text-emerald-400"}`}
        >
          {deltaText}
        </span>
      </div>
      <TrendChart
        points={points}
        tone={flat ? "flat" : rising ? "down" : "up"}
        formatValue={formatNumber}
        formatStamp={(t) =>
          new Date(t).toLocaleString(getActiveLocale(), {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          })
        }
        ariaLabel={i18nT("{value0} recorded scores over {value1} days", {
          value0: formatNumber(trend.points.length),
          value1: formatNumber(trend.days),
        })}
      />
    </div>
  );
}

const COMPONENT_CLASS: Record<string, string> = {
  linked_score: "bg-sky-500",
  active_links: "bg-orange-500",
  signals: "bg-violet-500",
};

/** The score as a bar out of 100, one segment per named part, so the eye
 *  reads "mostly linked score, a sliver of signals" before the numbers do. */
function ScoreBreakdownBar({
  score,
  label,
}: {
  score: NonNullable<EntityBrief["score"]>;
  label: (key: string, value: number) => string;
}) {
  const parts = score.components.filter((part) => part.contribution > 0);
  if (parts.length === 0) return null;
  return (
    <div className="mt-1" data-testid="node-summary-brief-breakdown">
      <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-muted" role="img" aria-label={label(parts[0].key, parts[0].value)}>
        {parts.map((part) => (
          <span
            key={part.key}
            className={`${COMPONENT_CLASS[part.key] ?? "bg-slate-400"} h-full`}
            style={{ width: `${Math.max(1, Math.min(100, part.contribution))}%` }}
            title={`${label(part.key, part.value)} → +${formatNumber(part.contribution)}`}
          />
        ))}
      </div>
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-caption text-muted-foreground">
        {parts.map((part) => (
          <span key={part.key} className="flex items-center gap-1">
            <span aria-hidden className={`inline-block h-1.5 w-1.5 rounded-full ${COMPONENT_CLASS[part.key] ?? "bg-slate-400"}`} />
            {label(part.key, part.value)}
            <span className="text-foreground">+{formatNumber(part.contribution)}</span>
          </span>
        ))}
      </div>
    </div>
  );
}

function SectionTitle({ children }: { children: string }) {
  return (
    <div className="mb-1 text-caption font-medium uppercase tracking-wide text-muted-foreground">
      {children}
    </div>
  );
}

function EntityName({
  id,
  name,
  onNavigate,
  className,
}: {
  id: string;
  name: string;
  onNavigate?: (nodeId: string) => void;
  className: string;
}) {
  return onNavigate ? (
    <button type="button" onClick={() => onNavigate(id)} className={`${className} hover:underline`}>
      {name}
    </button>
  ) : (
    <span className={className}>{name}</span>
  );
}

export function NodeSummaryBriefBody({
  brief,
  onNavigate,
}: {
  brief: EntityBrief;
  onNavigate?: (nodeId: string) => void;
}) {
  const { t: i18nT, formatDateTime } = useI18n();
  const { score, activity, signals, relationships } = brief;
  const bandLabel: Record<ScoreBand, string> = {
    low: i18nT("Low"),
    elevated: i18nT("Elevated"),
    high: i18nT("High"),
    severe: i18nT("Severe"),
  };
  const componentLabel = (key: string, value: number): string => {
    switch (key) {
      case "linked_score":
        return i18nT("Linked score {value0}", { value0: formatNumber(value) });
      case "active_links":
        return i18nT("{value0} active", { value0: formatNumber(value) });
      case "signals":
        return i18nT("{value0} signals", { value0: formatNumber(value) });
      default:
        return `${humanize(key)} ${formatNumber(value)}`;
    }
  };

  return (
    <div data-testid="node-summary-brief">
      <div className="mt-2 flex items-center gap-2 text-caption" data-testid="node-summary-brief-score">
        {score ? (
          <>
            <span
              className={`rounded-full px-2 py-0.5 text-caption font-medium ${BAND_CLASS[score.band]}`}
              title={score.components
                .map((part) => `${componentLabel(part.key, part.value)} → +${formatNumber(part.contribution)}`)
                .join("\n")}
            >
              {formatNumber(score.value)} · {bandLabel[score.band]}
            </span>
          </>
        ) : (
          <span className="text-caption text-muted-foreground">
            {i18nT("No score: nothing scored, active or reported around it")}
          </span>
        )}
      </div>
      {brief.completed_refresh ? (
        <div className="mt-1 text-caption text-muted-foreground" data-testid="node-summary-brief-refreshed">
          {i18nT("Updated")} <time dateTime={brief.as_of}>{formatDateTime(brief.as_of, { dateStyle: "medium", timeStyle: "short" })}</time>
        </div>
      ) : null}
      {score ? <ScoreBreakdownBar score={score} label={componentLabel} /> : null}
      {score && brief.trend ? <TrendMark trend={brief.trend} /> : null}
      {brief.learned_scores.length > 0 ? (
        <div className="mt-1 flex flex-wrap gap-x-2 text-caption text-muted-foreground" data-testid="node-summary-brief-learned">
          {brief.learned_scores.map((row) => (
            <span key={row.property}>
              {humanize(row.property)}{" "}
              <span className="font-medium text-foreground">{formatNumber(row.value)}</span>
            </span>
          ))}
        </div>
      ) : null}

      {relationships.length > 0 ? (
        <div className="mt-2 border-t border-border pt-2" data-testid="node-summary-brief-touches">
          <SectionTitle>{i18nT("Touches")}</SectionTitle>
          <div className="space-y-0.5">
            {relationships.slice(0, GROUP_ROWS).map((group) => (
              <div key={`${group.relationship_type}:${group.direction}`} className="px-1 text-caption">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="whitespace-pre-wrap [overflow-wrap:anywhere] text-muted-foreground">
                    {group.direction === "incoming" ? "← " : ""}
                    {humanize(group.relationship_type)}
                  </span>
                  <span className="min-w-0 max-w-[40%] text-right text-caption text-muted-foreground">{formatNumber(group.total)}</span>
                </div>
                <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                  {group.entities.map((entity, index) => (
                    <span key={entity.id}>
                      {index > 0 ? ", " : ""}
                      <EntityName id={entity.id} name={entity.name} onNavigate={onNavigate} className="text-foreground" />
                      {(entity.active_count ?? 0) > 0 || (entity.mention_count ?? 0) > 0 ? (
                        <span
                          className="text-caption text-muted-foreground"
                          data-testid="node-summary-brief-surroundings"
                          title={i18nT("What is going on around {value0}", { value0: entity.name })}
                        >
                          {" "}
                          {[
                            (entity.active_count ?? 0) > 0
                              ? i18nT("{value0} active", { value0: formatNumber(entity.active_count ?? 0) })
                              : null,
                            (entity.mention_count ?? 0) > 0
                              ? i18nT("{value0} news", { value0: formatNumber(entity.mention_count ?? 0) })
                              : null,
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                      ) : null}
                      {entity.glance && Object.keys(entity.glance).length > 0 ? (
                        <span
                          className="text-caption text-muted-foreground"
                          data-testid="node-summary-brief-glance"
                          title={Object.entries(entity.glance)
                            .map(([key, value]) => `${humanize(key)} ${formatNumber(value)}`)
                            .join(" · ")}
                        >
                          {" "}
                          {Object.values(entity.glance)
                            .map((value) => (value > 0 ? `+${formatNumber(value)}` : formatNumber(value)))
                            .join("/")}
                        </span>
                      ) : null}
                    </span>
                  ))}
                  {group.total > group.entities.length ? (
                    <span className="text-muted-foreground">
                      {i18nT(", +{value0} more", { value0: formatNumber(group.total - group.entities.length) })}
                    </span>
                  ) : null}
                </div>
              </div>
            ))}
            {relationships.length > GROUP_ROWS ? (
              <div className="px-1 text-caption text-muted-foreground">
                {i18nT("{value0} more kinds of connection", { value0: formatNumber(relationships.length - GROUP_ROWS) })}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      <div className="mt-2 border-t border-border pt-2" data-testid="node-summary-brief-now">
        <SectionTitle>{i18nT("Now")}</SectionTitle>
        {activity.active.length === 0 ? (
          <div className="px-1 text-caption text-muted-foreground">
            {activity.recent_count > 0
              ? i18nT("Nothing active; {value0} ended in the last 30 days", { value0: formatNumber(activity.recent_count) })
              : brief.timed_types.length > 0
                ? i18nT("Nothing active around it")
                : i18nT("No timed types declared, so nothing can be active")}
          </div>
        ) : (
          <div className="space-y-0.5">
            {activity.active.slice(0, ACTIVE_ROWS).map((row) => (
              <div key={row.id} className="flex items-center gap-2 px-1 text-caption">
                <EntityName id={row.id} name={row.name} onNavigate={onNavigate} className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere] text-left text-foreground" />
                <span className="min-w-0 max-w-[40%] text-right text-caption text-muted-foreground">
                  {row.ends
                    ? i18nT("until {value0}", { value0: formatDateTime(row.ends, DATE_FORMAT) })
                    : humanize(row.entity_type)}
                </span>
              </div>
            ))}
            {activity.active.length > ACTIVE_ROWS ? (
              <div className="px-1 text-caption text-muted-foreground">
                {i18nT("+{value0} more active", { value0: formatNumber(activity.active.length - ACTIVE_ROWS) })}
              </div>
            ) : null}
          </div>
        )}
      </div>

      {brief.nearby && brief.nearby.available ? (
        <div className="mt-2 border-t border-border pt-2" data-testid="node-summary-brief-nearby">
          <SectionTitle>
            {brief.nearby.total > 0
              ? i18nT("{value0} active within {value1} km", {
                  value0: formatNumber(brief.nearby.total),
                  value1: formatNumber(brief.nearby.radius_km),
                })
              : i18nT("Within {value0} km", { value0: formatNumber(brief.nearby.radius_km) })}
          </SectionTitle>
          {brief.nearby.active.length === 0 ? (
            <div className="px-1 text-caption text-muted-foreground">{i18nT("Nothing active nearby")}</div>
          ) : (
            <div className="space-y-0.5">
              {brief.nearby.active.map((row) => (
                <div key={row.id} className="flex items-center gap-2 px-1 text-caption">
                  <EntityName id={row.id} name={row.name} onNavigate={onNavigate} className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere] text-left text-foreground" />
                  <span className="min-w-0 max-w-[40%] text-right text-caption text-muted-foreground" title={humanize(row.entity_type)}>
                    {i18nT("{value0} km", { value0: formatNumber(Math.round(row.km)) })}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      ) : null}

      <div className="mt-2 border-t border-border pt-2" data-testid="node-summary-brief-signals">
        <SectionTitle>
          {brief.signal_total && brief.signal_total > signals.length
            ? i18nT("{value0} in the last {value1} days", {
                value0: formatNumber(brief.signal_total),
                value1: formatNumber(brief.signal_days),
              })
            : i18nT("Last {value0} days", { value0: formatNumber(brief.signal_days) })}
        </SectionTitle>
        {signals.length === 0 ? (
          <div className="px-1 text-caption text-muted-foreground">{i18nT("Nothing reported naming it or its connections")}</div>
        ) : (
          <div className="space-y-0.5">
            {signals.slice(0, SIGNAL_ROWS).map((row) => (
              <div key={row.id} className="flex items-center gap-2 px-1 text-caption" title={i18nT("Matched {value0}", { value0: row.matched })}>
                <EntityName id={row.id} name={row.name} onNavigate={onNavigate} className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere] text-left text-foreground" />
                <span className="min-w-0 max-w-[40%] text-right text-caption text-muted-foreground">{formatDateTime(row.at, DATE_FORMAT)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
