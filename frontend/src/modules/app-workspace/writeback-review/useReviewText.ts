import { useI18n } from "@/lib/i18n";

import { reviewSteps, summarize, targetText, type AccountStep } from "./model";
import type { WritebackReview, WritebackTarget } from "./types";

/** The sources a step unblocks, the first two by name so a long list stays one line. */
export function useSourceNames() {
  const { t: i18nT } = useI18n();
  return (step: AccountStep) => {
    const names = step.sources.map((source) => source.name);
    if (names.length <= 2) return names.join(", ");
    return i18nT(
      "{value0}, {value1} and {count, plural, one {# more} other {# more}}",
      {
        value0: names[0]!,
        value1: names[1]!,
        count: names.length - 2,
      },
    );
  };
}

/** The plain title of an allow step, named for the permission it grants. */
export function useAllowTitle() {
  const { t: i18nT } = useI18n();
  const sourceNames = useSourceNames();
  return (step: AccountStep) => {
    if (step.action === "google_drive.Row.update")
      return i18nT("Allow Lodge to edit Google Sheets");
    if (step.action === "google_directory.User.update")
      return i18nT("Allow Lodge to change Google Workspace staff accounts");
    if (step.action === "google_calendar.Event.update")
      return i18nT("Allow Lodge to edit Google Calendar events");
    return i18nT("Allow Lodge to edit {value0}", { value0: sourceNames(step) });
  };
}

/** Where a field's values live, the first three by name so a long list stays short. */
export function useTargetsText() {
  const { t: i18nT } = useI18n();
  return (targets: WritebackTarget[]) => {
    const shown = targets.slice(0, 3).map(targetText).join(", ");
    return targets.length > 3
      ? i18nT("{value0} and {count, plural, one {# more} other {# more}}", {
          value0: shown,
          count: targets.length - 3,
        })
      : shown;
  };
}

/** The review's headline: the outcome, then how many steps fix it. */
export function useReviewHeadline(review: WritebackReview) {
  const { t: i18nT } = useI18n();
  const allowTitle = useAllowTitle();
  const summary = summarize(review);
  const steps = reviewSteps(review);
  const readOnly = summary.readOnlyFields
    ? i18nT(
        "{count, plural, one {# field is read-only in Lodge because its source can’t take edits.} other {# fields are read-only in Lodge because their sources can’t take edits.}}",
        { count: summary.readOnlyFields },
      )
    : "";
  if (review.scope === "restricted")
    return {
      summary,
      steps,
      title: i18nT("Ask an administrator to check write-back"),
      detail: i18nT(
        "Your access does not show which sources this app’s edits reach.",
      ),
    };
  if (!summary.blockedFields) {
    if (!summary.fields && summary.readOnlyFields > 0)
      return {
        summary,
        steps,
        title: i18nT(
          "{count, plural, one {# source is read-only} other {All # sources are read-only}}",
          { count: summary.sources },
        ),
        detail: readOnly,
      };
    return {
      summary,
      steps,
      title: summary.fields
        ? i18nT(
            "{count, plural, one {Edits to # field reach its source} other {Edits to all # fields reach their sources}}",
            { count: summary.fields },
          )
        : i18nT("This app edits no fields that come from a source"),
      detail: [
        i18nT(
          "Every edit made in this app is written back to where the data came from.",
        ),
        readOnly,
      ]
        .filter(Boolean)
        .join(" "),
    };
  }
  const reach = summary.spreadsheets
    ? i18nT(
        "{count, plural, one {Edits to # field don’t reach its spreadsheet yet.} other {Edits to # fields don’t reach their spreadsheets yet.}}",
        { count: summary.blockedFields },
      )
    : i18nT(
        "{count, plural, one {Edits to # field don’t reach its source yet.} other {Edits to # fields don’t reach their sources yet.}}",
        { count: summary.blockedFields },
      );
  const meanwhile = summary.refusedFields
    ? i18nT(
        "{count, plural, one {Edits made meanwhile are saved in Lodge and sent once fixed, except to # field, which Lodge refuses until it is fixed.} other {Edits made meanwhile are saved in Lodge and sent once fixed, except to # fields, which Lodge refuses until they are fixed.}}",
        { count: summary.refusedFields },
      )
    : i18nT("Edits made meanwhile are saved in Lodge and sent once fixed.");
  return {
    summary,
    steps,
    title: reach,
    detail: [
      steps.count === 1 && steps.allow.length === 1
        ? i18nT("1 step left: {value0}.", {
            value0: allowTitle(steps.allow[0]!),
          })
        : steps.count
          ? i18nT(
              "{count, plural, one {Fix in # step.} other {Fix in # steps.}}",
              { count: steps.count },
            )
          : "",
      meanwhile,
    ]
      .filter(Boolean)
      .join(" "),
  };
}
