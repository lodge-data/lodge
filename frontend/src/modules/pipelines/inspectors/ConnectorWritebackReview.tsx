import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import {
  listManagedPipelineRunWritebacks,
  approveManagedPipelineWriteback,
  cancelManagedPipelineWriteback,
  retryManagedPipelineWriteback,
  type ManagedPipelineWritebackEffectRead,
} from "../managedPipelineRunsApi";

/** Review, approve, retry or cancel the provider writes one pipeline step queued. */
export function ConnectorWritebackReview({
  runId,
  runNodeId,
}: {
  runId: string;
  runNodeId: string;
}) {
  const { t: i18nT } = useI18n();
  const [effects, setEffects] = useState<ManagedPipelineWritebackEffectRead[]>(
    [],
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const reload = useCallback(async () => {
    try {
      const rows = await listManagedPipelineRunWritebacks(runId);
      setEffects(
        rows.filter(
          (row) =>
            row.run_node_id === runNodeId && row.target_kind === "connector_write",
        ),
      );
      setError(null);
    } catch {
      setError(i18nT("Could not load this step's writes."));
    }
  }, [runId, runNodeId, i18nT]);
  useEffect(() => {
    void reload();
  }, [reload]);
  async function act(
    effectId: string,
    action: typeof approveManagedPipelineWriteback,
  ) {
    setBusy(true);
    try {
      await action(effectId);
      await reload();
    } catch (failure) {
      setError(
        failure instanceof Error ? failure.message : i18nT("Writeback action failed."),
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="min-w-0 space-y-2" aria-label={i18nT("Connected-app writes")}>
      <div className="flex items-center justify-between gap-2 text-xs">
        <span>{i18nT("Connected-app writes")}</span>
        <Button
          size="sm"
          variant="ghost"
          disabled={busy}
          onClick={() => void reload()}
        >
          {i18nT("Refresh")}
        </Button>
      </div>
      {error ? (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      ) : null}
      {effects.map((effect) => (
        <div key={effect.id} className="border-t py-2 text-xs">
          <div className="flex justify-between gap-2">
            <span>{effect.status.replaceAll("_", " ")}</span>
            <span>{i18nT("{count} attempts", { count: effect.attempt_count })}</span>
          </div>
          <div className="max-h-64 overflow-auto py-2">
            <ReadableValue value={effect.payload.connector_write} />
          </div>
          {effect.result && Object.keys(effect.result).length > 0 ? (
            <details>
              <summary>{i18nT("Provider response")}</summary>
              <div className="max-h-64 overflow-auto">
                <ReadableValue value={effect.result} />
              </div>
            </details>
          ) : null}
          {effect.last_error ? (
            <p className="my-2 text-destructive">{effect.last_error}</p>
          ) : null}
          <div className="flex gap-2">
            {effect.status === "pending_review" ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() =>
                  void act(effect.id, approveManagedPipelineWriteback)
                }
              >
                {i18nT("Approve write")}
              </Button>
            ) : null}
            {["failed", "poisoned"].includes(effect.status) ? (
              <Button
                size="sm"
                disabled={busy}
                onClick={() =>
                  void act(effect.id, retryManagedPipelineWriteback)
                }
              >
                {i18nT("Retry")}
              </Button>
            ) : null}
            {!["sent", "cancelled", "sending"].includes(effect.status) ? (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() =>
                  void act(effect.id, cancelManagedPipelineWriteback)
                }
              >
                {i18nT("Cancel")}
              </Button>
            ) : null}
          </div>
        </div>
      ))}
    </section>
  );
}

function ReadableValue({ value }: { value: unknown }) {
  if (Array.isArray(value))
    return (
      <ol className="list-decimal space-y-1 pl-5">
        {value.map((item, index) => (
          <li key={index}>
            <ReadableValue value={item} />
          </li>
        ))}
      </ol>
    );
  if (value && typeof value === "object")
    return (
      <dl className="space-y-1">
        {Object.entries(value).map(([key, item]) => (
          <div key={key} className="min-w-0">
            <dt className="font-medium">{key.replaceAll("_", " ")}</dt>
            <dd className="whitespace-pre-wrap break-words pl-2">
              <ReadableValue value={item} />
            </dd>
          </div>
        ))}
      </dl>
    );
  return <span>{value == null ? "—" : String(value)}</span>;
}
