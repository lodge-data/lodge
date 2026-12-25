import { toast } from "sonner";
import { defineSourceText } from "@/lib/i18n";
import {
  formatWritebackCellPreview,
  type SourceWritebackOutcome,
} from "@/modules/tabular-ontology/sourceWriteback";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isBranchDeferredOutcome(value: unknown): value is SourceWritebackOutcome {
  if (!isRecord(value) || value.status !== "not_written") return false;
  if (value.deferred_on_branch === true) return true;
  return (
    typeof value.message === "string" &&
    value.message.toLowerCase().includes("made on a branch")
  );
}

function safeExternalUrl(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "https:" || parsed.protocol === "http:"
      ? parsed.toString()
      : null;
  } catch {
    return null;
  }
}

export function extractBranchWritebackOutcomes(
  response: unknown,
): SourceWritebackOutcome[] {
  if (!isRecord(response)) return [];
  const direct = Array.isArray(response.source_writeback)
    ? response.source_writeback
    : [];
  const nested =
    isRecord(response.result) && Array.isArray(response.result.source_writeback)
      ? response.result.source_writeback
      : [];
  return [...direct, ...nested].filter(isBranchDeferredOutcome);
}

/** Show an immediate dry-run receipt when an app write runs on a branch,
 * showing the exact external cell and value that merge will write, with a
 * direct link to open the cell and a dismiss button (auto-dismissing after 12s). */
export function notifyBranchWritebackPreview(response: unknown): void {
  const outcomes = extractBranchWritebackOutcomes(response);
  if (outcomes.length === 0) return;
  const previews = outcomes.map((outcome) =>
    formatWritebackCellPreview({
      locations: outcome.locations,
      read_value: outcome.read_value,
      source_value: outcome.source_value,
      lodge_value: outcome.lodge_value,
      property: outcome.property,
    }),
  );
  const summary =
    previews.length === 1
      ? defineSourceText(
          "Would update {preview} when this branch merges.",
          { preview: previews[0] },
        )
      : defineSourceText(
          "Would update {preview} (+{more} more) when this branch merges.",
          { preview: previews[0], more: String(previews.length - 1) },
        );
  const targetUrl = outcomes
    .flatMap((outcome) => outcome.location_urls ?? [])
    .map(safeExternalUrl)
    .find((url): url is string => url !== null);

  toast.info(defineSourceText("Branch preview — source not updated yet"), {
    description: summary,
    duration: 12_000,
    closeButton: true,
    ...(targetUrl
      ? {
          action: {
            label: defineSourceText("Open cell"),
            onClick: () => {
              window.open(targetUrl, "_blank", "noopener,noreferrer");
            },
          },
        }
      : {}),
  });
}
