import { Section } from "./EntityDetailPanelParts";
import { formatFactValue, humanize } from "./entityDetailFacts";
import {
  type EntityTimeSeriesSnapshot as Snapshot,
  useEntityTimeSeriesSnapshot,
} from "./useEntityTimeSeriesSnapshot";
import { useI18n } from "@/lib/i18n";

interface EntityTemporalSnapshotProps {
  entityId: string;
  projectId: string | null;
  asOfEpochSeconds: number | null;
}

export function EntityTemporalSnapshot({
  entityId,
  projectId,
  asOfEpochSeconds,
}: EntityTemporalSnapshotProps) {
  const { snapshot, loading, error } = useEntityTimeSeriesSnapshot(
    entityId,
    projectId,
    asOfEpochSeconds,
  );
  if (asOfEpochSeconds === null) return null;

  return (
    <EntityTemporalSnapshotView
      asOfEpochSeconds={asOfEpochSeconds}
      snapshot={snapshot}
      loading={loading}
      error={error}
    />
  );
}

export function EntityTemporalSnapshotView({
  asOfEpochSeconds,
  snapshot,
  loading,
  error,
}: {
  asOfEpochSeconds: number;
  snapshot: Snapshot | null;
  loading: boolean;
  error: string | null;
}) {
  const { t: i18nT } = useI18n();
  if (!loading && !error && (!snapshot || snapshot.values.length === 0)) {
    return null;
  }
  const selectedYear = new Date(asOfEpochSeconds * 1000).getUTCFullYear();
  return (
    <Section title={i18nT("Values in {value0}", { value0: selectedYear })}>
      {loading ? (
        <div className="space-y-1">
          {Array.from({ length: 4 }).map((_, index) => (
            <div
              key={index}
              className="h-8 animate-pulse rounded border border-border bg-muted/25"
            />
          ))}
        </div>
      ) : error ? (
        <p className="rounded border border-destructive/30 bg-destructive/5 px-2 py-1.5 text-caption text-destructive">
          {error}
        </p>
      ) : snapshot && snapshot.values.length > 0 ? (
        <dl className="divide-y divide-border rounded border border-border bg-background">
          {snapshot.values.map((item) => (
            <div
              key={item.property_name}
              className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] items-baseline gap-2 px-2 py-1.5"
            >
              <dt className="truncate text-caption font-medium uppercase text-muted-foreground">
                {humanize(item.property_name.replace(/_history$/, ""))}
              </dt>
              <dd className="min-w-0 text-right text-xs text-foreground">
                <span className="break-words">
                  {formatFactValue(item.value)}
                </span>
                {item.observed_at ? (
                  <span className="ml-1.5 whitespace-nowrap text-[9px] tabular-nums text-muted-foreground">
                    {formatObservedYear(item.observed_at, selectedYear)}
                  </span>
                ) : null}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </Section>
  );
}

function formatObservedYear(observedAt: string, selectedYear: number): string {
  const observedYear = new Date(observedAt).getUTCFullYear();
  return observedYear === selectedYear ? "recorded" : `from ${observedYear}`;
}
