import { useI18n } from "@/lib/i18n";
import { liveCountsOf } from "@/modules/machine-intake/api";
import {
  IntakeHealthBadge,
  LastMessageAge,
} from "@/modules/machine-intake/IntakeHealth";

/** What a live source step is doing right now, on its canvas card: receiving
 *  health, how long since the last message, and what the latest window added. */
export function LiveSourceLine({ counts }: { counts: unknown }) {
  const { t: i18nT, formatCompactNumber, formatNumber } = useI18n();
  const { health, window } = liveCountsOf(counts);
  if (!health) return null;
  return (
    <div
      className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-muted-foreground"
      data-testid="pipeline-node-live-source"
    >
      <IntakeHealthBadge health={health} />
      <span>
        <LastMessageAge health={health} />
      </span>
      {window ? (
        <span title={formatNumber(window.rows_appended)}>
          {i18nT("+{rows} rows last window", {
            rows: formatCompactNumber(window.rows_appended),
          })}
        </span>
      ) : null}
      <span title={formatNumber(health.messages_accepted)}>
        {i18nT("{count} stored", {
          count: formatCompactNumber(health.messages_accepted),
        })}
      </span>
    </div>
  );
}
