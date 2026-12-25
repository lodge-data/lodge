import { IconShieldCheck } from "@tabler/icons-react";
import { lazy, Suspense, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  AssetInfoSection,
  AssetInfoToolSkeleton,
} from "@/modules/asset-info/AssetInfoLayout";
import type { AssetKind } from "@/modules/workspace/api";
import { AssetLineageGraph } from "./AssetLineageGraph";
import type { LineageResponse } from "./api";
import { lineageNodeKey } from "./lineageFolding";
import { useAssetLineage } from "./useAssetLineage";
import { useI18n } from "@/lib/i18n";

const LazyAssetLineageNetworkView = lazy(() =>
  import("./AssetLineageNetworkView").then((module) => ({
    default: module.AssetLineageNetworkView,
  })),
);

interface AssetLineageSectionProps {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
  compact?: boolean;
}

type View = "lineage" | "network";
type LineageDepth = 1 | 2 | 4 | 8;

const LINEAGE_DEPTH_OPTIONS = [1, 2, 4, 8] as const;
const NETWORK_HOP_OPTIONS = [1, 2, 3] as const;
const DEFAULT_DEPTH = 4;
const DEFAULT_NETWORK_HOPS = 2;
const LINEAGE_DEPTH_LABEL: Record<LineageDepth, string> = {
  1: "1",
  2: "2",
  4: "4",
  8: "8",
};
const NETWORK_HOP_LABEL: Record<(typeof NETWORK_HOP_OPTIONS)[number], string> =
  {
    1: "1",
    2: "2",
    3: "3",
  };

/** Prominent provenance navigator for asset info pages. */
export function AssetLineageSection({
  projectId,
  assetKind,
  assetId,
  compact = false,
}: AssetLineageSectionProps) {
  if (!projectId || !assetId) return null;
  return (
    <AssetLineageSectionInner
      projectId={projectId}
      assetKind={assetKind}
      assetId={assetId}
      compact={compact}
    />
  );
}

function AssetLineageSectionInner({
  projectId,
  assetKind,
  assetId,
  compact,
}: {
  projectId: string;
  assetKind: AssetKind;
  assetId: string;
  compact: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [view, setView] = useState<View>("lineage");
  const [depth, setDepth] = useState<LineageDepth>(DEFAULT_DEPTH);
  const [networkHops, setNetworkHops] =
    useState<(typeof NETWORK_HOP_OPTIONS)[number]>(DEFAULT_NETWORK_HOPS);
  const showNetwork = assetKind === "entity";
  const selectedView: View = showNetwork ? view : "lineage";

  return (
    <AssetInfoSection
      icon={<IconShieldCheck className="h-4 w-4 text-muted-foreground" />}
      data-testid="asset-lineage-section"
      className="xl:col-span-2"
      contentClassName="max-h-none overflow-visible pr-0"
      action={
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1">
            <Button
              type="button"
              size="xs"
              variant={selectedView === "lineage" ? "default" : "outline"}
              onClick={() => setView("lineage")}
            >
              {i18nT("Lineage")}
            </Button>
            {showNetwork ? (
              <Button
                type="button"
                size="xs"
                variant={selectedView === "network" ? "default" : "outline"}
                onClick={() => setView("network")}
              >
                {i18nT("Network")}
              </Button>
            ) : null}
          </div>
          {selectedView === "network" ? (
            <div
              className="flex items-center gap-1 rounded-md border border-border px-1 py-0.5"
              aria-label={i18nT("Network hops")}
            >
              <span className="px-1 text-caption font-medium text-muted-foreground">
                {i18nT("Hops")}
              </span>
              {NETWORK_HOP_OPTIONS.map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => setNetworkHops(option)}
                  aria-label={i18nT(
                    "{count, plural, one {# hop} other {# hops}}",
                    {
                      count: option,
                    },
                  )}
                  className={`rounded px-1.5 py-0.5 text-caption ${
                    networkHops === option
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {NETWORK_HOP_LABEL[option]}
                </button>
              ))}
            </div>
          ) : (
            <div
              className="flex items-center gap-1 rounded-md border border-border px-1 py-0.5"
              aria-label={i18nT("Downstream hops")}
            >
              <span className="px-1 text-caption font-medium text-muted-foreground">
                {i18nT("Hops")}
              </span>
              {LINEAGE_DEPTH_OPTIONS.map((option) => (
                <button
                  key={option}
                  type="button"
                  onClick={() => setDepth(option)}
                  aria-label={i18nT(
                    "{count, plural, one {# hop} other {# hops}}",
                    {
                      count: option,
                    },
                  )}
                  className={`rounded px-1.5 py-0.5 text-caption ${
                    depth === option
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {LINEAGE_DEPTH_LABEL[option]}
                </button>
              ))}
            </div>
          )}
        </div>
      }
    >
      {selectedView === "lineage" ? (
        <LineageMapView
          assetKind={assetKind}
          assetId={assetId}
          depth={depth}
          compact={compact}
        />
      ) : (
        <Suspense fallback={<AssetInfoToolSkeleton rows={5} />}>
          <LazyAssetLineageNetworkView
            projectId={projectId}
            entityId={assetId}
            hops={networkHops}
          />
        </Suspense>
      )}
    </AssetInfoSection>
  );
}

function LineageMapView({
  assetKind,
  assetId,
  depth,
  compact,
}: {
  assetKind: AssetKind;
  assetId: string;
  depth: number;
  compact: boolean;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [focusedNodeKey, setFocusedNodeKey] = useState<string>(
    lineageNodeKey(assetKind, assetId),
  );
  const state = useAssetLineage(assetKind, assetId, depth);

  if (state.status === "loading") {
    return <AssetInfoToolSkeleton rows={5} />;
  }

  if (state.status === "error") {
    return (
      <div className="text-destructive text-sm">{i18nT(state.message)}</div>
    );
  }

  const hasEdges =
    state.upstream.edges.length > 0 || state.downstream.edges.length > 0;
  const truncated = [state.upstream.limits, state.downstream.limits].some(
    (limits) =>
      limits?.node_limit_reached ||
      limits?.edge_limit_reached ||
      limits?.time_limit_reached,
  );

  return (
    <div className="grid gap-2.5">
      <AssetLineageGraph
        originKind={assetKind}
        originId={assetId}
        upstream={state.upstream}
        downstream={state.downstream}
        focusedNodeKey={focusedNodeKey}
        onFocusNode={setFocusedNodeKey}
        className={
          compact
            ? "h-[clamp(360px,55dvh,640px)] min-h-[360px] w-full"
            : "h-[clamp(480px,65dvh,800px)] min-h-[480px] w-full"
        }
      />
      {truncated ? (
        <p className="text-muted-foreground text-xs">
          {i18nRich(
            "Showing every source and the closest {value0} assets; more depend on this one. Lower the hop count to explore a tighter neighborhood.",
            {
              value0: new Set(
                [...state.upstream.nodes, ...state.downstream.nodes].map(
                  (node) => lineageNodeKey(node.kind, node.id),
                ),
              ).size,
            },
          )}
        </p>
      ) : null}
      {!hasEdges ? (
        <p className="text-muted-foreground text-xs">
          {i18nT("No recorded upstream or downstream lineage yet.")}
        </p>
      ) : null}
    </div>
  );
}

export type { LineageResponse };
