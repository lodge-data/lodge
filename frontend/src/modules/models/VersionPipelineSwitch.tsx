import { useI18n } from "@/lib/i18n";

import type { ModelVersion } from "./api";
import { runsOnly, type PipelineRow } from "./versionPipelines";

/** The pipelines a version could run in, as checkboxes; pipelines already on it are shown, not offered. */
export function VersionPipelineSwitch({
  version,
  rows,
  loading,
  failed,
  selected,
  onSelectedChange,
}: {
  version: ModelVersion;
  rows: PipelineRow[];
  loading: boolean;
  failed: string | null;
  selected: string[];
  onSelectedChange: (next: string[]) => void;
}) {
  const { t: i18nT } = useI18n();
  if (loading) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("Loading pipelines…")}
      </p>
    );
  }
  if (failed) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("Pipelines could not be listed: {value0}", { value0: failed })}
      </p>
    );
  }
  if (rows.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        {i18nT("No pipeline predicts with this model yet.")}
      </p>
    );
  }
  return (
    <fieldset className="grid gap-1.5" data-testid="version-pipeline-switch">
      <legend className="mb-1 text-xs font-medium">
        {i18nT("Run version {value0} in these pipelines", {
          value0: version.version,
        })}
      </legend>
      {rows.map((row) => {
        const current = runsOnly(row, version);
        return (
          <label
            key={row.definitionId}
            className="flex items-start gap-2 text-xs"
            data-testid="version-pipeline-option"
          >
            <input
              type="checkbox"
              className="mt-0.5"
              disabled={current}
              checked={current || selected.includes(row.definitionId)}
              onChange={(event) =>
                onSelectedChange(
                  event.target.checked
                    ? [...selected, row.definitionId]
                    : selected.filter((id) => id !== row.definitionId),
                )
              }
            />
            <span className="min-w-0">
              <span className="block break-words font-medium">{row.name}</span>
              <span className="block text-muted-foreground">
                {current
                  ? i18nT("Already runs this version")
                  : i18nT("Runs version {value0} now", {
                      value0: row.versions.join(", "),
                    })}
              </span>
            </span>
          </label>
        );
      })}
    </fieldset>
  );
}
