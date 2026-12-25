import { useState } from "react";
import { useI18n } from "@/lib/i18n";
import type { TabularOntologyMapping } from "./api";
import type { TimeSeriesPropertyEntry } from "./AggregationChoiceCard";
import {
  TIME_SERIES_SHADOWS,
  type TimeSeriesShadow,
} from "./timeSeriesShadows";

const LABELS: Record<TimeSeriesShadow, string> = {
  latest: "Latest value",
  first: "First value",
  mean: "Average",
  sum: "Sum",
  min: "Minimum",
  max: "Maximum",
  count: "Count",
};

export function SummaryRepairFields({
  mapping,
  values,
  onChange,
  disabled,
}: {
  mapping: TabularOntologyMapping;
  values: Record<string, TimeSeriesShadow>;
  onChange: (values: Record<string, TimeSeriesShadow>) => void;
  disabled: boolean;
}) {
  const { t } = useI18n();
  const [search, setSearch] = useState("");
  const properties = (mapping.mapping_config.time_series_properties ??
    []) as TimeSeriesPropertyEntry[];
  const numeric = properties.filter((p) => p.value_type === "number");
  return (
    <div className="min-w-0 space-y-2">
      <p className="text-xs text-muted-foreground">
        {t(
          "Choose a summary for each numeric property. Reuse cached observations; keep every recorded value and relationship.",
        )}
      </p>
      <input
        aria-label={t("Find a property")}
        placeholder={t("Find a property")}
        value={search}
        onChange={(e) => setSearch(e.target.value)}
        className="h-8 w-full rounded border bg-background px-2 text-sm"
      />
      <div className="max-h-64 overflow-y-auto">
        <table className="w-full table-fixed text-sm">
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th className="w-1/2 py-1">{t("Property")}</th>
              <th>{t("Profile summary")}</th>
            </tr>
          </thead>
          <tbody>
            {numeric
              .filter((p) =>
                p.property.toLowerCase().includes(search.toLowerCase()),
              )
              .map((p) => (
                <tr key={p.property} className="border-t">
                  <th className="break-words py-1 pr-2 text-left font-normal">
                    {p.property}
                  </th>
                  <td className="py-1">
                    <select
                      aria-label={t("Summary for {property}", {
                        property: p.property,
                      })}
                      className="h-8 w-full rounded border bg-background px-2"
                      disabled={disabled}
                      value={values[p.property] ?? p.shadow ?? "latest"}
                      onChange={(e) => {
                        const next = { ...values };
                        const fn = e.target.value as TimeSeriesShadow;
                        if (fn === (p.shadow ?? "latest"))
                          delete next[p.property];
                        else next[p.property] = fn;
                        onChange(next);
                      }}
                    >
                      {TIME_SERIES_SHADOWS.map((fn) => (
                        <option key={fn} value={fn}>
                          {t(LABELS[fn])}
                        </option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      {!numeric.length && (
        <p className="text-sm text-muted-foreground">
          {t("This mapping has no numeric time-series properties.")}
        </p>
      )}
    </div>
  );
}
