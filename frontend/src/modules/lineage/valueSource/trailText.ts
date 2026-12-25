import type { useI18n } from "@/lib/i18n";
import { formatFactValue } from "@/modules/network-analysis/entityDetailFacts";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { RowOriginProducer } from "./rowOriginApi";

type Translate = ReturnType<typeof useI18n>["t"];

/** A stored value as plain text, formatted as entity pages show facts. */
export function cellText(value: unknown, i18nT: Translate): string {
  if (value === null || value === undefined || value === "") return i18nT("empty");
  return formatFactValue(value);
}

/** Why a value nothing has set has no source. */
export function emptyValueText(i18nT: Translate): string {
  return i18nT("This value is empty. Nothing has set it yet, so it has no source.");
}

/** The step that wrote a row from the rows above it. */
export function producerTitle(producer: RowOriginProducer | null, i18nT: Translate): string {
  if (!producer) return i18nT("Uploaded table");
  if (producer.kind === "transform") {
    const name = producer.name ?? i18nT("Untitled transform");
    if (producer.language === "sql") return i18nT("SQL transform {value0}", { value0: name });
    if (producer.language === "python") return i18nT("Python transform {value0}", { value0: name });
    return i18nT("Transform {value0}", { value0: name });
  }
  if (producer.kind === "connector") return i18nT("Synced by {value0}", { value0: producer.name ?? "" });
  return i18nT("Pipeline step");
}

export function producerHref(producer: RowOriginProducer | null, projectId: string | null): string | null {
  if (!producer?.id || !projectId) return null;
  if (producer.kind === "transform") return getAssetKindMeta("transform").detailPath(projectId, producer.id);
  if (producer.kind === "connector") return getAssetKindMeta("connector").detailPath(projectId, producer.id);
  return null;
}

/** Why the trail could not be followed further than a step, in plain words. */
export function untracedText(reason: string | null, i18nT: Translate): string {
  switch (reason) {
    case "python":
      return i18nT(
        "This step is Python code that does not say which input rows made each row, so the trail stops here. Its code can name them in a __lodge_row_sources column.",
      );
    case "python_invalid":
      return i18nT("This step's code named input rows it did not read, so none of its rows were recorded.");
    case "too_many_rows":
      return i18nT("This step wrote more than two million rows, which is more than Lodge traces in one run.");
    case "input_changed":
      return i18nT("An input changed while this step ran, so its rows were not traced. The next run traces them.");
    case "postgres_input":
      return i18nT("This step reads a table kept in the older storage format, which cannot be traced.");
    default:
      return i18nT("Lodge could not trace rows through this step's query, so the trail stops here.");
  }
}

/** A table hidden from everyone until someone confirms a sheet change. */
export function heldTableText(i18nT: Translate): string {
  return i18nT(
    "This table is hidden until someone confirms a change to the sheet that decides who can see it. A project admin can confirm it in the hidden records box on the project's Home page.",
  );
}
