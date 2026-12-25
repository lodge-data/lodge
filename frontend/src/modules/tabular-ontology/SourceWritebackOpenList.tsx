import { useCallback, useEffect, useState } from "react";
import { IconLoader2, IconRefresh } from "@tabler/icons-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { defineSourceText, formatDateTime, useI18n } from "@/lib/i18n";

import {
  formatWritebackCellPreview,
  listOpenSourceWritebacks,
  retrySourceWriteback,
  sourceWritebackRefusal,
  writebackValueText,
  type SourceWritebackLedgerItem,
} from "./sourceWriteback";

/** Edits kept in Lodge but not written to their source, with a retry each. */
export function SourceWritebackOpenList({
  mappingId,
  onChanged,
}: {
  mappingId: string;
  onChanged: () => void;
}) {
  const { t: i18nT, locale } = useI18n();
  const [items, setItems] = useState<SourceWritebackLedgerItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);

  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const load = useCallback(async (offset = 0) => {
    setLoading(true);
    try {
      const response = await listOpenSourceWritebacks(mappingId, offset);
      setItems((current) => offset ? [...(current ?? []), ...response.items] : response.items);
      setHasMore(response.has_more);
      setError(null);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Could not load the edits not written to the source"),
      );
    } finally {
      setLoading(false);
    }
  }, [mappingId]);

  useEffect(() => {
    void load();
  }, [load]);

  const retry = async (item: SourceWritebackLedgerItem) => {
    setRetrying(item.id);
    try {
      const response = await retrySourceWriteback(item.id);
      const outcome = response.source_writeback.find(
        ({ status }) => !["written", "overwritten", "unchanged"].includes(status),
      );
      if (!response.source_writeback.length) {
        toast.error(defineSourceText("Retry failed"));
      } else if (outcome) {
        toast.error(
          defineSourceText("Still not written to the source: {reason}", {
            reason: outcome.message ?? "",
          }),
        );
      } else {
        toast.success(defineSourceText("Written to the source"));
      }
    } catch (cause) {
      toast.error(retryFailure(cause));
    } finally {
      setRetrying(null);
      await load();
      onChanged();
    }
  };

  if (error) return <p className="text-destructive">{error}</p>;
  if (!items) {
    return (
      <p className="flex items-center gap-1.5 text-muted-foreground">
        <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
        {i18nT("Loading edits not written to the source...")}
      </p>
    );
  }
  if (items.length === 0) {
    return (
      <p className="text-muted-foreground" data-testid="source-writeback-open-empty">
        {i18nT("Every edit has reached its source.")}
      </p>
    );
  }
  return (
    <ul className="space-y-1" data-testid="source-writeback-open-list">
      {items.map((item) => {
        const isBranchPreview =
          item.status === "not_written" &&
          (item.reason ?? "").toLowerCase().includes("made on a branch");
        const cellPreview = item.location
          ? formatWritebackCellPreview({
              location: item.location,
              read_value: item.read_value,
              source_value: item.source_value,
              lodge_value: item.lodge_value,
              property: item.property,
            })
          : null;
        return (
          <li
            key={item.id}
            className="flex items-start justify-between gap-2 rounded border border-border px-2 py-1.5"
          >
            <div className="min-w-0 space-y-0.5">
              <p className="truncate">
                {i18nT("{property} set to {value}", {
                  property: item.property,
                  value: writebackValueText(item.lodge_value) || i18nT("empty"),
                })}
              </p>
              {cellPreview ? (
                <p className="break-words text-foreground">
                  {item.location_url ? (
                    <a
                      href={item.location_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="underline decoration-border underline-offset-2 hover:decoration-foreground"
                    >
                      {cellPreview} ↗
                    </a>
                  ) : (
                    cellPreview
                  )}
                </p>
              ) : null}
              {item.reason ? (
                <p className="text-muted-foreground">{item.reason}</p>
              ) : null}
              <p className="text-muted-foreground">
                {formatDateTime(item.created_at, locale)}
              </p>
            </div>
            {isBranchPreview ? (
              <span className="shrink-0 text-caption text-muted-foreground">
                {i18nT("Writes on merge")}
              </span>
            ) : (
              <Button
                type="button"
                variant="outline"
                size="xs"
                onClick={() => void retry(item)}
                disabled={loading || retrying !== null}
                data-testid={`source-writeback-retry-${item.id}`}
              >
                {retrying === item.id ? (
                  <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <IconRefresh className="h-3.5 w-3.5" />
                )}
                {i18nT("Retry")}
              </Button>
            )}
          </li>
        );
      })}
      {hasMore && (
        <li>
          <Button type="button" size="xs" variant="outline" disabled={loading || retrying !== null}
            data-testid="source-writeback-more" onClick={() => void load(items.length)}>
            {i18nT("Load more")}
          </Button>
        </li>
      )}
    </ul>
  );
}

/** A refused retry answers 409 with the outcome; its message says why. */
function retryFailure(cause: unknown): string {
  const refusal = sourceWritebackRefusal(cause);
  if (refusal) return refusal.outcomes[0].message ?? refusal.message;
  return cause instanceof Error
    ? cause.message
    : defineSourceText("Retry failed");
}
