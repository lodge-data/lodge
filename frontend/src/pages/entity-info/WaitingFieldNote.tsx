import { IconClockHour4 } from "@tabler/icons-react";

import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText } from "@/lib/i18n";

import { waitingText } from "./sourceWritebackFeedback";

/**
 * A field whose edit is saved in Lodge and queued for its source: Lodge may
 * not edit that source yet, and writes the edit as soon as it may.
 */
export function WaitingFieldNote({
  places,
}: {
  places: (string | null)[] | undefined;
}) {
  if (!places?.length) return null;
  const text = defineSourceText("Saved. {next}", { next: waitingText(places) });
  return (
    <LightweightTooltip label={text}>
      <span
        role="img"
        tabIndex={0}
        aria-label={text}
        data-testid="writeback-waiting"
        className="inline-flex shrink-0 items-center text-sky-600 dark:text-sky-400"
      >
        <IconClockHour4 className="size-3.5" aria-hidden />
      </span>
    </LightweightTooltip>
  );
}
