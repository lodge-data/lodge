import { defineSourceText as i18nT } from "@/lib/i18n";
import type {
  ApplyingJob,
  LiveSummary,
  PersonGroupChange,
  RecordGroup,
  RuleChange,
} from "./api";

function amount(count: number, total: number, group: RecordGroup): string {
  if (count === 0) return i18nT("no {plural}", { plural: group.plural });
  if (total > 0 && count === total)
    return total === 1
      ? i18nT("the one {singular}", { singular: group.singular })
      : i18nT("all {total} {plural}", { total, plural: group.plural });
  return i18nT("{count} of {total} {plural}", {
    count,
    total,
    plural: group.plural,
  });
}

/** "Theo Harlan will see 12 of 240 athletes, up from 3." */
export function changeSentence(
  name: string,
  counts: PersonGroupChange,
  group: RecordGroup,
): string {
  const after = amount(counts.after, counts.total, group);
  if (
    counts.after === counts.before &&
    counts.gained.length === 0 &&
    counts.lost.length === 0
  )
    return i18nT("{name} keeps seeing {after}.", { name, after });
  if (counts.after > counts.before)
    return i18nT("{name} will see {after}, up from {before}.", {
      name,
      after,
      before: counts.before,
    });
  if (counts.after < counts.before)
    return i18nT("{name} will see {after}, down from {before}.", {
      name,
      after,
      before: counts.before,
    });
  return i18nT("{name} will see {after}, a different set than today.", {
    name,
    after,
  });
}

/** "Theo Harlan sees 12 of 240 athletes." for the live view. */
export function liveSentence(
  name: string,
  count: number,
  total: number,
  group: RecordGroup,
): string {
  return i18nT("{name} sees {amount}.", {
    name,
    amount: amount(count, total, group),
  });
}

/** "Can open it because they manage this athlete." */
export function reasonSentence(canOpen: boolean, reason: string): string {
  return canOpen
    ? i18nT("Can open it because {reason}.", { reason })
    : i18nT("Cannot open it because {reason}.", { reason });
}

/** The kind of record a group key names, or a neutral stand-in. */
export function groupOf(groups: RecordGroup[], key: string): RecordGroup {
  return (
    groups.find((group) => group.key === key) ?? {
      key,
      singular: i18nT("record"),
      plural: i18nT("records"),
      total: 0,
    }
  );
}

/** Whether rules are still being applied, so live counts are not final yet. */
export function stillUpdating(result: LiveSummary): boolean {
  return result.rules_applying > 0 || result.records_on_hold > 0;
}

/** What a live read says about an approved change, in one sentence. */
export function confirmationSentence(
  result: LiveSummary,
  rechecking = false,
): string {
  if (stillUpdating(result))
    return rechecking
      ? i18nT("Access is still being updated. Checking again shortly.")
      : i18nT("Access is still being updated. Check again in a moment.");
  const mismatches = result.preview_comparison?.mismatches ?? 0;
  if (mismatches === 0)
    return i18nT("Live access matches what was approved, for every person.");
  return i18nT(
    "{count, plural, one {# count differs} other {# counts differ}} from what was approved.",
    { count: mismatches },
  );
}

/** What the change does to one rule, as a short label beside its name. */
export function ruleChangeLabel(change: RuleChange["change"]): string {
  switch (change) {
    case "created":
      return i18nT("New rule");
    case "deleted":
      return i18nT("Removed");
    case "inputs_approved":
      return i18nT("Starts counting what it reads");
    case "inputs_withdrawn":
      return i18nT("Stops counting what it reads");
    case "changed":
      return i18nT("Changed");
  }
}

/** What one piece of approval work does, in a line. */
export function applyingSentence(job: ApplyingJob): string {
  const rule = job.rule_name ?? i18nT("a removed rule");
  if (job.kind === "input_approve" && job.source_kind === "mapping")
    return i18nT("Reviewing rows from the mapping “{mapping}” for “{rule}”", {
      mapping: job.mapping_name ?? i18nT("a removed mapping"),
      rule,
    });
  if (job.kind === "input_approve")
    return i18nT("Reviewing the records “{rule}” reads", { rule });
  if (job.kind === "rule_remove")
    return i18nT("Removing “{rule}” from every record and person", { rule });
  return i18nT("Applying “{rule}” to every record and person", { rule });
}

/**
 * How far one piece of work is, with the time left at its pace so far.
 * The total is an estimate, so a scan can pass it while it finishes.
 */
export function progressSentence(
  job: Pick<ApplyingJob, "status" | "processed" | "total" | "started_at">,
  now: number,
): string {
  if (job.status === "succeeded") return i18nT("Done.");
  if (job.status === "failed")
    return i18nT("Stopped. Open the Jobs tab to retry it.");
  if (job.status === "cancelled") return i18nT("Cancelled.");
  if (job.status === "queued") return i18nT("Waiting to start.");
  const total = job.total ?? 0;
  if (total <= 0 || job.processed >= total)
    return i18nT(
      "{processed, plural, one {# record} other {# records}} checked, finishing up.",
      { processed: job.processed },
    );
  const started = job.started_at ? Date.parse(job.started_at) : NaN;
  const elapsed = (now - started) / 1000;
  const counted = i18nT("{processed} of about {total} checked.", {
    processed: job.processed.toLocaleString(),
    total: total.toLocaleString(),
  });
  if (!Number.isFinite(elapsed) || elapsed <= 0 || job.processed === 0)
    return counted;
  const seconds = ((total - job.processed) * elapsed) / job.processed;
  if (seconds < 60)
    return i18nT("{counted} Less than a minute left.", { counted });
  const minutes = Math.round(seconds / 60);
  if (minutes < 90)
    return i18nT(
      "{counted} About {minutes, plural, one {# minute} other {# minutes}} left.",
      { counted, minutes },
    );
  return i18nT(
    "{counted} About {hours, plural, one {# hour} other {# hours}} left.",
    { counted, hours: Math.round(minutes / 60) },
  );
}
