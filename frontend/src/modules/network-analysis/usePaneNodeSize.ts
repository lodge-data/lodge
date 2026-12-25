import { useCallback, useState } from "react";

import { useI18n } from "@/lib/i18n";
import {
  NODE_SIZE_VALUES,
  nodeSizeFromSizeMetric,
  sizeMetricFromCommand,
} from "./nodeSize";
import type { NetworkCommandResult } from "./paneHandle";
import { DEFAULT_SIZE_METRIC, type SizeMetric } from "./types";

/** Why a pane refuses a command's size, or null when it can apply it. */
export function sizeCommandRefusal(
  cmd: Record<string, unknown>,
  supported: readonly SizeMetric[] | null,
): "invalid" | "unsupported" | null {
  const requested = sizeMetricFromCommand(cmd);
  if (requested === "invalid") return "invalid";
  if (requested !== null && supported && !supported.includes(requested)) {
    return "unsupported";
  }
  return null;
}

/**
 * Node sizing for a pane body that keeps its own view state (mapping and
 * publication panes): the state, its ``node_size`` getState value, and the
 * command handling every pane shares.
 *
 * ``supported`` names the sizes this pane can actually draw. A pane whose
 * nodes carry no graph metrics (a mapping) refuses the metrics it would draw
 * as uniform, so what an agent or app is told always matches the canvas.
 */
export function usePaneNodeSize(
  initial: SizeMetric | null | undefined,
  supported: readonly SizeMetric[] | null = null,
) {
  const { t: i18nT } = useI18n();
  // A restored size this pane cannot draw starts at the default instead of
  // being reported while the canvas draws something else.
  const [sizeMetric, setSizeMetric] = useState<SizeMetric>(() =>
    initial && (!supported || supported.includes(initial))
      ? initial
      : DEFAULT_SIZE_METRIC,
  );

  /** Validate a command's size. A refusal is returned before the caller
   *  applies anything, so a bad command leaves the pane as it was. */
  const checkSizeCommand = useCallback(
    (cmd: Record<string, unknown>): NetworkCommandResult | null => {
      const refusal = sizeCommandRefusal(cmd, supported);
      if (refusal === "invalid") {
        return {
          ok: false,
          message: i18nT("node_size must be one of {values}", {
            values: NODE_SIZE_VALUES.join(", "),
          }),
        };
      }
      if (refusal === "unsupported" && supported) {
        return {
          ok: false,
          message: i18nT("This pane can size nodes by {values}", {
            values: supported.map(nodeSizeFromSizeMetric).join(", "),
          }),
        };
      }
      return null;
    },
    [i18nT, supported],
  );

  const applySizeCommand = useCallback((cmd: Record<string, unknown>) => {
    const requested = sizeMetricFromCommand(cmd);
    if (requested !== null && requested !== "invalid") {
      setSizeMetric(requested);
    }
  }, []);

  const resetSize = useCallback(() => setSizeMetric(DEFAULT_SIZE_METRIC), []);

  return {
    sizeMetric,
    setSizeMetric,
    nodeSize: nodeSizeFromSizeMetric(sizeMetric),
    checkSizeCommand,
    applySizeCommand,
    resetSize,
  };
}
