import { IconActivity } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { ApiRequestError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { AssetInfoSection } from "@/modules/asset-info/AssetInfoLayout";
import {
  listAssetActivity,
  type ActivityEntry,
  type ActivityPage,
} from "@/modules/activity/api";
import { actorLabel, formatVerb, relativeTime } from "@/modules/activity/verbs";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";

const VISIBLE_ACTIVITY_ROWS = 8;

function errMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiRequestError) return e.message || fallback;
  return fallback;
}

interface AssetActivitySectionProps {
  assetKind: AssetKind;
  assetId: string | undefined;
}

/** Shows the activity feed for one asset on its info page. Mounted
 * alongside notes / lineage / quality / glossary / share. Hides
 * itself entirely when ``assetId`` is missing (loading parent) or
 * when there's no activity + no error — keeps brand-new assets from
 * rendering a permanently-empty section. */
export function AssetActivitySection({
  assetKind,
  assetId,
}: AssetActivitySectionProps) {
  const { t: i18nT } = useI18n();
  const [entries, setEntries] = useState<ActivityEntry[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(
    async (append: boolean, nextCursor: string | null) => {
      if (!assetId) return;
      if (append) setLoadingMore(true);
      else setLoading(true);
      setErr(null);
      try {
        const page: ActivityPage = await listAssetActivity(assetKind, assetId, {
          cursor: nextCursor ?? undefined,
          limit: 25,
        });
        setEntries((prev) =>
          append ? [...prev, ...page.entries] : page.entries,
        );
        setCursor(page.next_cursor);
      } catch (e) {
        setErr(errMessage(e, "Unable to load activity"));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [assetKind, assetId],
  );

  useEffect(() => {
    void load(false, null);
  }, [load]);

  if (!assetId) return null;

  // Hide the section entirely when the asset has no history and we
  // haven't hit an error. Empty state on a just-created asset would
  // be pure noise — lineage + quality sections do the same.
  if (!loading && !err && entries.length === 0) return null;

  return (
    <AssetInfoSection
      title={i18nT("Activity")}
      icon={<IconActivity size={16} className="text-muted-foreground" />}
    >
      {err && (
        <div className="mb-2 rounded-md border border-destructive/40 bg-destructive/10 p-2 text-xs text-destructive">
          {err}
        </div>
      )}
      {loading && entries.length === 0 && (
        <ActivitySkeleton label={i18nT("Loading…")} />
      )}
      {entries.length > 0 && <CompactActivityList entries={entries} />}
      {cursor && (
        <div className="mt-2 flex justify-center">
          <Button
            variant="ghost"
            size="xs"
            disabled={loadingMore}
            onClick={() => void load(true, cursor)}
          >
            {loadingMore ? i18nT("Loading…") : i18nT("Load more")}
          </Button>
        </div>
      )}
    </AssetInfoSection>
  );
}

/** Rows shaped like ActivityRow, so the list does not jump when it loads. */
function ActivitySkeleton({ label }: { label: string }) {
  return (
    <ol className="space-y-0.5" role="status" aria-label={label}>
      {[40, 58, 47].map((width) => (
        <li key={width} className="flex h-6 items-center gap-1.5 px-1">
          <Skeleton className="h-3 w-16 shrink-0 rounded" />
          <div style={{ width: `${width}%` }}>
            <Skeleton className="h-3 rounded" />
          </div>
          <Skeleton className="ml-auto h-3 w-10 shrink-0 rounded" />
        </li>
      ))}
    </ol>
  );
}

function CompactActivityList({ entries }: { entries: ActivityEntry[] }) {
  const { t: i18nT } = useI18n();
  const visible = entries.slice(0, VISIBLE_ACTIVITY_ROWS);
  const hidden = entries.slice(VISIBLE_ACTIVITY_ROWS);

  return (
    <div className="space-y-1">
      <ol className="space-y-0.5">
        {visible.map((entry) => (
          <ActivityRow key={entry.id} entry={entry} />
        ))}
      </ol>
      {hidden.length > 0 ? (
        <details>
          <summary className="cursor-pointer rounded px-1 py-0.5 text-caption text-muted-foreground hover:bg-surface-hover hover:text-foreground">
            {i18nT("{value0} older events", { value0: hidden.length })}
          </summary>
          <ol className="mt-1 space-y-0.5">
            {hidden.map((entry) => (
              <ActivityRow key={entry.id} entry={entry} />
            ))}
          </ol>
        </details>
      ) : null}
    </div>
  );
}

function ActivityRow({ entry }: { entry: ActivityEntry }) {
  const { t: i18nT } = useI18n();
  const actor = actorLabel(entry);
  const verb = formatVerb(entry);
  const time = relativeTime(entry.emitted_at);
  return (
    <li
      className="flex h-6 min-w-0 items-center gap-1.5 rounded px-1 text-xs hover:bg-surface-hover"
      data-testid="asset-activity-row"
      title={i18nT("{value0} {value1} · {value2}", {
        value0: actor,
        value1: verb,
        value2: time,
      })}
    >
      <span
        className={
          entry.actor_display_name
            ? "max-w-[120px] shrink-0 truncate text-caption text-muted-foreground"
            : "max-w-[120px] shrink-0 truncate font-mono text-caption text-muted-foreground"
        }
      >
        {actor}
      </span>
      <span className="min-w-0 flex-1 truncate">{verb}</span>
      <span className="shrink-0 text-caption text-muted-foreground">
        {time}
      </span>
    </li>
  );
}
