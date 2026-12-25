import { IconLoader2 } from "@tabler/icons-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import type { ModelVersion } from "./api";

const fieldClass =
  "h-8 rounded border border-input bg-background px-2 text-sm focus:outline-none focus:ring-2 focus:ring-ring";

/** Where a model's editable source begins: a version's own files, or the reference model. */
export function ModelSourceStart({
  versions,
  busy,
  error,
  replacing,
  blockedBase = false,
  progress = null,
  stopping = false,
  onStart,
  onCancel,
  onStop = null,
}: {
  versions: ModelVersion[];
  busy: boolean;
  error: string | null;
  replacing: boolean;
  /** The saved draft's base version is withheld, so the draft cannot be opened. */
  blockedBase?: boolean;
  /** How much of the version's bundle has been read, 0 to 100, while starting from it. */
  progress?: number | null;
  stopping?: boolean;
  onStart: (
    origin: { versionId: string } | { template: true },
  ) => Promise<void>;
  onCancel: (() => void) | null;
  /** Stop a start that is still reading the version's bundle. */
  onStop?: (() => void) | null;
}) {
  const { t: i18nT } = useI18n();
  const bundles = versions.filter(
    (version) => version.training_summary.bundle && version.state !== "retired",
  );
  const [versionId, setVersionId] = useState(bundles[0]?.id ?? "");
  const chosen = bundles.some((version) => version.id === versionId)
    ? versionId
    : (bundles[0]?.id ?? "");

  return (
    <div
      className="grid max-w-xl gap-3 p-3 text-xs"
      data-testid="model-source-start"
      aria-busy={busy}
    >
      <p className="text-muted-foreground">
        {blockedBase
          ? i18nT(
              "This draft started from a version whose original training inputs changed after it was trained, so it cannot be opened. Start a new draft from another version or the reference model. Earlier revisions are kept.",
            )
          : replacing
            ? i18nT(
                "Starting over replaces the editable source. Earlier revisions are kept.",
              )
            : i18nT("This model has no editable source yet.")}
      </p>
      {bundles.length > 0 ? (
        <div className="flex items-center gap-2">
          <select
            className={`${fieldClass} min-w-0 flex-1`}
            disabled={busy}
            value={chosen}
            aria-label={i18nT("Version to start from")}
            onChange={(event) => setVersionId(event.target.value)}
          >
            {bundles.map((version) => (
              <option key={version.id} value={version.id}>
                {i18nT("Version {value0}", { value0: version.version })}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            disabled={busy || !chosen}
            onClick={() => void onStart({ versionId: chosen })}
            data-testid="start-from-version"
          >
            {busy ? <IconLoader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            {busy
              ? i18nT("Preparing source…")
              : i18nT("Start from this version")}
          </Button>
        </div>
      ) : null}
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          variant={bundles.length > 0 ? "outline" : "default"}
          disabled={busy}
          onClick={() => void onStart({ template: true })}
          data-testid="start-from-template"
        >
          {i18nT("Start from the template")}
        </Button>
        {onCancel ? (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onCancel}>
            {i18nT("Cancel")}
          </Button>
        ) : null}
      </div>
      {busy ? (
        <div className="flex items-center gap-2">
          <p role="status" className="min-w-0 flex-1 text-muted-foreground">
            {progress
              ? i18nT("Reading the version’s files… {value0}%", { value0: progress })
              : i18nT(
                  "Reading the version’s files. Large model bundles take longer to open.",
                )}
          </p>
          {onStop ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={stopping}
              onClick={onStop}
              data-testid="source-start-stop"
            >
              {stopping ? i18nT("Stopping…") : i18nT("Stop")}
            </Button>
          ) : null}
        </div>
      ) : null}
      {error ? (
        <p className="text-destructive" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
