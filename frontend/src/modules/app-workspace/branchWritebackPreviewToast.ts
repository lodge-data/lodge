import { createElement, type ReactNode } from "react";
import { toast } from "sonner";
import { defineSourceText } from "@/lib/i18n";
import {
  writebackValueText,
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

function valueText(value: unknown): string {
  return writebackValueText(value) || defineSourceText("empty");
}

/** What the merge will write: where, then the change on its own line, then when. */
function previewDescription(
  outcome: SourceWritebackOutcome,
  more: number,
  targetUrl: string | null,
): ReactNode {
  const where = outcome.locations?.length
    ? outcome.locations.join(", ")
    : outcome.property;
  const next = outcome.source_value ?? outcome.lodge_value;
  const before = writebackValueText(outcome.read_value);
  const link = targetUrl
    ? createElement(
        "a",
        {
          href: targetUrl,
          target: "_blank",
          rel: "noopener noreferrer",
          className: "font-medium text-foreground underline underline-offset-2",
        },
        defineSourceText("Open cell"),
      )
    : null;
  return createElement(
    "div",
    { className: "mt-1 space-y-1.5 text-xs text-muted-foreground" },
    createElement(
      "div",
      { className: "text-sm text-foreground" },
      before ? `${before} → ${valueText(next)}` : valueText(next),
    ),
    createElement("div", { className: "break-words" }, where),
    more > 0
      ? createElement(
          "div",
          null,
          defineSourceText("+{more} more", { more: String(more) }),
        )
      : null,
    link,
  );
}

/** Show an immediate receipt when an app write runs on a branch: the source
 * cell and value that merging will write, with a link to the cell. It stays
 * for 8s and has a dismiss button. */
export function notifyBranchWritebackPreview(response: unknown): void {
  const outcomes = extractBranchWritebackOutcomes(response);
  if (outcomes.length === 0) return;
  const targetUrl =
    outcomes
      .flatMap((outcome) => outcome.location_urls ?? [])
      .map(safeExternalUrl)
      .find((url): url is string => url !== null) ?? null;

  toast.info(
    defineSourceText("Saved. The source updates when this branch merges."),
    {
      description: previewDescription(
        outcomes[0],
        outcomes.length - 1,
        targetUrl,
      ),
      duration: 8_000,
      closeButton: true,
    },
  );
}
