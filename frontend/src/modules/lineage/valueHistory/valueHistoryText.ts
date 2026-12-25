import type { useI18n } from "@/lib/i18n";
import { cellText } from "../valueSource/trailText";
import type {
  HistoryCause,
  HistoryEvent,
  HistoryPerson,
  MappingRunCause,
} from "./valueHistoryApi";

type Translate = ReturnType<typeof useI18n>["t"];

/** Who acted, in the reader's words. A published app's viewer sees "Someone". */
export function personText(person: HistoryPerson | null | undefined, i18nT: Translate): string | null {
  if (!person) return null;
  return person.name ?? i18nT("Someone");
}

function byline(text: string, person: HistoryPerson | null | undefined, i18nT: Translate): string {
  const who = personText(person, i18nT);
  return who ? i18nT("{value0} by {value1}", { value0: text, value1: who }) : text;
}

/** What a mapping run read, in one line: "Synced from Invoices sheet". */
function runText(cause: MappingRunCause, i18nT: Translate): string {
  const from = cause.source?.name ?? cause.mapping?.name;
  const text = from ? i18nT("Synced from {value0}", { value0: from }) : i18nT("Synced from a source");
  return byline(text, cause.triggered_by, i18nT);
}

/** Who or what made a change, in one line. */
export function causeText(cause: HistoryCause | null, i18nT: Translate): string {
  if (!cause) return i18nT("Not recorded");
  switch (cause.kind) {
    case "mapping_run":
      return runText(cause as MappingRunCause, i18nT);
    case "manual_edit":
      return byline(i18nT("Edited"), "by" in cause ? cause.by : null, i18nT);
    case "operation": {
      const name = "name" in cause && cause.name ? cause.name : i18nT("An action");
      return byline(name, "by" in cause ? cause.by : null, i18nT);
    }
    case "dated_value":
      return byline(i18nT("Dated value recorded"), "by" in cause ? cause.by : null, i18nT);
    case "merge":
      return byline(i18nT("Merged as a duplicate"), "by" in cause ? cause.by : null, i18nT);
    case "removed":
      return byline(i18nT("Removed"), "by" in cause ? cause.by : null, i18nT);
    case "restored":
      return byline(i18nT("Restored"), "by" in cause ? cause.by : null, i18nT);
    case "write": {
      const source = "source" in cause && cause.source && typeof cause.source === "object"
        ? cause.source.name
        : null;
      const text = source ? i18nT("Written from {value0}", { value0: source }) : i18nT("Written");
      return byline(text, "by" in cause ? cause.by : null, i18nT);
    }
    case "asset": {
      const name = "name" in cause ? cause.name : null;
      return name ? i18nT("From {value0}", { value0: name }) : i18nT("From a source not shared with you");
    }
    case "unrecorded":
      return i18nT("Not recorded");
    default:
      return byline(i18nT("Changed"), "by" in cause ? cause.by : null, i18nT);
  }
}

/** The change itself: "300 → 450", "Created", "Row removed". */
export function changeText(event: HistoryEvent, i18nT: Translate): string {
  const value = () => cellText(event.value, i18nT);
  const previous = () => cellText(event.previous_value, i18nT);
  switch (event.kind) {
    case "created":
      return i18nT("Created");
    case "removed":
      return i18nT("Removed");
    case "restored":
      return i18nT("Restored");
    case "source_row_added":
      return event.value_known
        ? i18nT("Row added: {value0}", { value0: value() })
        : i18nT("Row added");
    case "source_row_removed":
      return event.previous_known
        ? i18nT("Row removed (was {value0})", { value0: previous() })
        : i18nT("Row removed");
    case "merge":
      if (event.previous_known && event.value_known) {
        return i18nT("{value0} → {value1}", { value0: previous(), value1: value() });
      }
      return i18nT("Merged with another record");
    default:
      if (event.previous_known && event.value_known) {
        return i18nT("{value0} → {value1}", { value0: previous(), value1: value() });
      }
      if (event.value_known) return i18nT("Set to {value0}", { value0: value() });
      return i18nT("Changed (the earlier value isn't kept)");
  }
}

/** Why a sync brought a different value: what changed upstream of its source. */
export function upstreamLines(cause: HistoryCause | null, i18nT: Translate): string[] {
  if (!cause || cause.kind !== "mapping_run") return [];
  const run = cause as MappingRunCause;
  const lines: string[] = [];
  if (run.source && run.source.first_read) {
    lines.push(i18nT("First sync of {value0}", { value0: run.source.name }));
  } else if (run.source && !run.source.same_version) {
    lines.push(i18nT("{value0} changed since the previous sync", { value0: run.source.name }));
  }
  if (run.mapping?.edited_at) {
    lines.push(i18nT("Mapping {value0} was edited", { value0: run.mapping.name }));
  }
  for (const edit of run.edits) {
    lines.push(
      byline(
        i18nT("Transform {value0} edited", { value0: edit.name ?? i18nT("Untitled transform") }),
        edit.edited_by,
        i18nT,
      ),
    );
  }
  for (const input of run.changed_inputs) {
    lines.push(i18nT("{value0} changed", { value0: input.name ?? i18nT("An input table") }));
  }
  if (run.withheld) lines.push(i18nT("Other upstream changes aren't shared with you"));
  if (run.cut_short) lines.push(i18nT("Some upstream steps weren't checked"));
  return lines;
}
