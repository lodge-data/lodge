import { useCallback, useRef } from "react";
import { CATEGORICAL_PALETTE } from "./mapping-visuals";
import { isEntityTypeColor } from "./nodeColorSource";
import {
  maxNodeVisualMetricValue,
  nodeVisualMetricValue,
} from "./network-visual-metrics";
import type { ColorMode, GraphNode, SizeMetric } from "./types";

function colorForIndex(i: number): string {
  return CATEGORICAL_PALETTE[i % CATEGORICAL_PALETTE.length];
}

export function useGraphVisualProps(entityTypeColors?: ReadonlyMap<string, string>) {
  // Stable color maps
  const typeColorMap = useRef<Record<string, string>>({});
  const fallbackTypeColors = useRef<Record<string, string>>({});
  const communityColorMap = useRef<Record<number, string>>({});
  const declaredColors = useRef(entityTypeColors);
  declaredColors.current = entityTypeColors;

  const getTypeColor = useCallback((type: string, colors?: ReadonlyMap<string, string>) => {
    if (!fallbackTypeColors.current[type]) {
      const idx = Object.keys(fallbackTypeColors.current).length;
      fallbackTypeColors.current[type] = colorForIndex(idx);
    }
    const declared = colors?.get(type);
    typeColorMap.current[type] = isEntityTypeColor(declared) ? declared : fallbackTypeColors.current[type];
    return typeColorMap.current[type];
  }, []);

  const getCommunityColor = useCallback((community: number) => {
    if (!communityColorMap.current[community]) {
      const idx = Object.keys(communityColorMap.current).length;
      communityColorMap.current[community] = colorForIndex(idx);
    }
    return communityColorMap.current[community];
  }, []);

  const applyVisualProps = useCallback(
    (
      rawNodes: GraphNode[],
      metric: SizeMetric,
      mode: ColorMode,
      colors: ReadonlyMap<string, string> | undefined = declaredColors.current,
    ): GraphNode[] => {
      const maxVal = maxNodeVisualMetricValue(rawNodes, metric);

      for (const n of rawNodes) {
        const raw = nodeVisualMetricValue(n, metric);
        const normalized = raw / maxVal;
        n.val = 2 + normalized * 20;

        n.color =
          mode === "entity_type"
            ? getTypeColor(n.entity_type, colors)
            : getCommunityColor(n.metrics.community);
      }
      return rawNodes.slice();
    },
    [getTypeColor, getCommunityColor],
  );

  return { applyVisualProps, typeColorMap };
}
