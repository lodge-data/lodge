import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import type { SizeMetric } from "./types";
import { viewToggleClass } from "./viewToggleClass";

/** Named beside the label when an agent or app chose a metric other than
 *  connections, so the toggle never claims the nodes are uniform. */
const OTHER_METRIC_LABELS: Partial<Record<SizeMetric, LocalizedText>> = {
  pagerank: defineText("Importance"),
  betweenness: defineText("Bridging"),
  mention_count: defineText("Mentions"),
};

const VARIANT_CLASSES = {
  inline: {
    on: "shrink-0 rounded border selection-glass px-1.5 py-0.5 text-xs font-medium text-foreground",
    off: "shrink-0 rounded border border-border px-1.5 py-0.5 text-xs text-muted-foreground hover:bg-surface-hover hover:text-foreground",
  },
  "dark-header": {
    on: "h-7 flex-none border border-cyan-400/60 bg-cyan-400/15 px-1.5 text-caption text-cyan-100",
    off: "h-7 flex-none border border-white/15 bg-zinc-900 px-1.5 text-caption text-zinc-200 hover:border-white/30",
  },
} as const;

/**
 * "Size by connections": off draws every node at one size (the default), on
 * sizes each node by how many relationships it has. Any non-uniform metric
 * reads as on, and turning the toggle off returns to uniform.
 */
export function NodeSizeToggle({
  sizeMetric,
  onChange,
  variant = "row",
}: {
  sizeMetric: SizeMetric;
  onChange: (metric: SizeMetric) => void;
  /** ``row`` fills a view settings panel like its sibling toggles,
   *  ``inline`` sits in a pane's compact header row, and ``dark-header``
   *  matches the public graph viewer's chrome. */
  variant?: "row" | keyof typeof VARIANT_CLASSES;
}) {
  const { t: i18nT } = useI18n();
  const on = sizeMetric !== "uniform";
  const otherMetric = OTHER_METRIC_LABELS[sizeMetric];
  const className =
    variant === "row"
      ? viewToggleClass(on)
      : VARIANT_CLASSES[variant][on ? "on" : "off"];
  return (
    <button
      type="button"
      aria-pressed={on}
      data-testid="toggle-size-by-connections"
      onClick={() => onChange(on ? "uniform" : "degree")}
      className={className}
    >
      {i18nT("Size by connections")}
      {otherMetric ? (
        <span className={variant === "row" ? "float-right" : "ml-1"}>
          {i18nT(otherMetric)}
        </span>
      ) : null}
    </button>
  );
}
