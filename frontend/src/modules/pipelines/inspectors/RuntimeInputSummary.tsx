import type { ConnectorRuntimeInputDetail } from "./connectorInspectorRuntime";
import { useI18n } from "@/lib/i18n";
import { getActiveLocale } from "@/lib/i18n";

export function RuntimeInputSummary({
  details,
}: {
  details: ConnectorRuntimeInputDetail[];
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  if (details.length === 0) return null;
  return (
    <div className="rounded-md border selection-tint px-3 py-2 text-xs">
      <div className="font-medium text-foreground">
        {i18nT("Runtime inputs from canvas")}
      </div>
      <div className="mt-2 space-y-1.5">
        {details.map((detail) => (
          <div
            key={`${detail.upstreamNodeKey}:${detail.configField}`}
            className="grid gap-1 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)]"
          >
            <div className="min-w-0">
              <span className="text-muted-foreground">{i18nT("Input")}</span>{" "}
              <span className="font-medium">{detail.fieldLabel}</span>
            </div>
            <div className="min-w-0 truncate">
              <span className="text-muted-foreground">{i18nT("from")}</span>{" "}
              <span className="font-medium">{detail.outputLabel}</span>
              {detail.datatableOption?.rowCount !== undefined && (
                <span className="text-muted-foreground">
                  {i18nRich("( {value0} rows)", {
                    value0:
                      detail.datatableOption.rowCount.toLocaleString(
                        getActiveLocale(),
                      ),
                  })}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
      <p className="mt-2 text-caption text-muted-foreground">
        {i18nT(
          "These fields are filled from upstream outputs when the pipeline runs, so they are hidden from the manual connector settings below.",
        )}
      </p>
    </div>
  );
}
