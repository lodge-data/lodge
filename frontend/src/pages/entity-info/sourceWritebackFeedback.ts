import { defineSourceText } from "@/lib/i18n";
import { showSuccessToast, showWarningToast } from "@/lib/toastBus";
import {
  sourceWritebackRefusal,
  writebackValueText,
  type SourceWritebackOutcome,
} from "@/modules/tabular-ontology/sourceWriteback";

/** The `source_writeback` outcomes a profile edit or recorded change
 * answered with; empty when the edited values were not read from a source. */
export function sourceWritebackOutcomes(response: unknown): SourceWritebackOutcome[] {
  if (!response || typeof response !== "object") return [];
  const outcomes = (response as { source_writeback?: unknown }).source_writeback;
  return Array.isArray(outcomes) ? (outcomes as SourceWritebackOutcome[]) : [];
}

function shown(value: unknown): string {
  return writebackValueText(value) || defineSourceText("empty");
}

function where(outcome: SourceWritebackOutcome): string {
  return outcome.locations.length > 0
    ? outcome.locations.join(", ")
    : outcome.mapping_name;
}

/** The sentence for an edit that reached (or already matched) its source;
 * null for an outcome that is not a success. */
function writtenLine(outcome: SourceWritebackOutcome): string | null {
  if (outcome.status === "written") {
    return defineSourceText("Written to {location}.", { location: where(outcome) });
  }
  if (outcome.status === "overwritten") {
    return defineSourceText(
      "Written to {location}, replacing the source's newer value {current}, which is kept in history.",
      {
        location: where(outcome),
        current: outcome.source_current_values.join(", ") || shown(outcome.read_value),
      },
    );
  }
  if (outcome.status === "unchanged") {
    return defineSourceText("{location} already holds this value.", {
      location: where(outcome),
    });
  }
  return null;
}

/** Where a queued edit goes and what it waits for. ``null`` is an edit whose
 * column is still to be picked, so no cell is known yet. */
export function waitingText(places: (string | null)[]): string {
  const named = [...new Set(places.filter((place): place is string => Boolean(place)))];
  return named.length
    ? defineSourceText("Will reach {location} once Lodge may edit it.", {
        location: named.join(", "),
      })
    : defineSourceText("Will reach its source once someone picks the column it comes from.");
}

/** Tell the person what happened at the source after a saved edit: one quiet
 * confirmation naming where it was written or queued, and a visible notice for
 * each value kept in Lodge but not written to its source. */
export function announceSavedEdit(savedMessage: string, outcomes: SourceWritebackOutcome[]) {
  const written = outcomes.map(writtenLine).filter((line): line is string => line !== null);
  const queued = outcomes.filter((outcome) => outcome.status === "queued");
  if (queued.length) {
    written.push(
      waitingText(queued.map((outcome) => (outcome.locations.length ? where(outcome) : null))),
    );
  }
  showSuccessToast([savedMessage, ...written].join(" "));
  for (const outcome of outcomes) {
    if (outcome.status !== "not_written") continue;
    showWarningToast(
      defineSourceText(
        "{property} is saved in Lodge but not written to {source}: {reason}",
        {
          property: outcome.property,
          source: outcome.mapping_name,
          reason: outcome.message ?? defineSourceText("no reason was given"),
        },
      ),
    );
  }
}

/** The message for an edit the source refused, naming both values, or null
 * when `error` is not a write-back refusal. */
export function refusedEditMessage(error: unknown): string | null {
  const refusal = sourceWritebackRefusal(error);
  if (!refusal) return null;
  const lines = refusal.outcomes.map((outcome) => {
    if (outcome.status === "conflict_refused") {
      return defineSourceText(
        "{property} changed in {source} since Lodge read it. Your edit: {mine}. The source now holds: {theirs}. Nothing was saved; review the source value and edit again.",
        {
          property: outcome.property,
          source: where(outcome),
          mine: shown(outcome.lodge_value),
          theirs: outcome.source_current_values.join(", ") || defineSourceText("empty"),
        },
      );
    }
    if (outcome.status === "refused" || outcome.status === "not_written") {
      return defineSourceText("{property} cannot be written to {source}: {reason}", {
        property: outcome.property,
        source: outcome.mapping_name,
        reason: outcome.message ?? refusal.message,
      });
    }
    return null;
  });
  const shownLines = lines.filter((line): line is string => line !== null);
  return shownLines.length > 0 ? shownLines.join(" ") : refusal.message;
}
