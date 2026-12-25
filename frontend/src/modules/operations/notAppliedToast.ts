import { toast } from "sonner";
import { defineSourceText } from "@/lib/i18n";

/** A value an operation run carried that did not become the record's value. */
interface NotAppliedValue {
  property: string;
  /** `hand_edit`: a person's hand edit stood against an automation's value.
   * `not_current`: a dated value that does not hold now. */
  reason: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNotAppliedValue(value: unknown): value is NotAppliedValue {
  return (
    isRecord(value) &&
    typeof value.property === "string" &&
    typeof value.reason === "string"
  );
}

function notAppliedValues(run: unknown): NotAppliedValue[] {
  if (!isRecord(run) || !isRecord(run.result)) return [];
  const values = run.result.not_applied;
  return Array.isArray(values) ? values.filter(isNotAppliedValue) : [];
}

function propertyNames(values: NotAppliedValue[]): string {
  return [...new Set(values.map((value) => value.property))].join(", ");
}

/** Say which of a finished run's values the record did not take, and why. A
 * run can succeed without changing a field, and silence would read as "saved".
 * Returns the run so a caller can wrap the request that finished it. */
export function warnNotApplied<Run>(run: Run): Run {
  const values = notAppliedValues(run);
  const kept = values.filter((value) => value.reason === "hand_edit");
  const dated = values.filter((value) => value.reason !== "hand_edit");
  if (kept.length > 0) {
    toast.warning(
      defineSourceText("Not changed: {properties}", {
        properties: propertyNames(kept),
      }),
      {
        description: defineSourceText(
          "A person edited this by hand, and an automation does not replace a hand edit. Neither Lodge nor the source was changed.",
        ),
        duration: 12_000,
        closeButton: true,
      },
    );
  }
  if (dated.length > 0) {
    toast.info(
      defineSourceText("Added to history only: {properties}", {
        properties: propertyNames(dated),
      }),
      {
        description: defineSourceText(
          "The value that holds now is unchanged, in Lodge and in the source.",
        ),
        duration: 12_000,
        closeButton: true,
      },
    );
  }
  return run;
}
