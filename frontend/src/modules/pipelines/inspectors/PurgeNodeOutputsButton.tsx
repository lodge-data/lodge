import { useState } from "react";

import {
  purgeManagedPipelineNodeOutputs,
  type PurgeNodeOutputsResult,
} from "../managedPipelineDefinitionsApi";
import { defineSourceText, useI18n } from "@/lib/i18n";

/**
 * Purge every document/file/datatable a pipeline node produced across all of
 * its runs. Destructive and admin-only; the backend scopes deletion to the
 * node's own outputs within the project.
 */
export function PurgeNodeOutputsButton({
  definitionId,
  nodeKey,
  className,
}: {
  definitionId: string;
  nodeKey: string;
  className?: string;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [purging, setPurging] = useState(false);
  const [result, setResult] = useState<PurgeNodeOutputsResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const handlePurge = async () => {
    if (
      !window.confirm(
        i18nT(
          'Permanently delete all documents, files, and tables produced by "{value0}" across every run? This cannot be undone.',
          { value0: nodeKey },
        ),
      )
    ) {
      return;
    }
    setPurging(true);
    setError(null);
    setResult(null);
    try {
      setResult(await purgeManagedPipelineNodeOutputs(definitionId, nodeKey));
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to purge outputs"));
    } finally {
      setPurging(false);
    }
  };

  return (
    <div className={`flex flex-wrap items-center gap-2 ${className ?? ""}`}>
      <button
        type="button"
        onClick={() => void handlePurge()}
        disabled={purging}
        className="rounded border border-destructive/40 px-2 py-1 text-caption font-medium text-destructive hover:bg-destructive/5 disabled:opacity-50"
      >
        {purging ? i18nT("Purging…") : i18nT("Purge outputs")}
      </button>
      {result ? (
        <span className="text-caption text-muted-foreground">
          {i18nRich("Purged {value0} docs, {value1} files, {value2} tables", {
            value0: result.documents_deleted,
            value1: result.files_deleted,
            value2: result.datatables_deleted,
          })}
        </span>
      ) : null}
      {error ? (
        <span className="text-caption text-destructive">{error}</span>
      ) : null}
    </div>
  );
}
