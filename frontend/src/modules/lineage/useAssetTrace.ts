import { useEffect, useState } from "react";
import type { AssetKind } from "@/modules/workspace/api";
import {
  fetchAssetTrace,
  type AssetTraceResponse,
  type LineageDirection,
} from "./api";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export type TraceLoadState =
  | { status: "loading" }
  | { status: "ready"; trace: AssetTraceResponse }
  | { status: "error"; message: LocalizedText };

export function useAssetTrace(
  assetKind: AssetKind,
  assetId: string,
  opts: {
    direction?: LineageDirection;
    depth?: number;
    maxNodes?: number;
    maxMs?: number;
    locator?: Record<string, unknown> | null;
    locatorRole?: "auto" | "source" | "target" | "either";
  } = {},
): TraceLoadState {
  const [state, setState] = useState<TraceLoadState>({ status: "loading" });
  const direction = opts.direction ?? "both";
  const depth = opts.depth ?? 3;
  const maxNodes = opts.maxNodes ?? 100;
  const maxMs = opts.maxMs;
  const locator = opts.locator ?? null;
  const locatorRole = opts.locatorRole;

  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (!cancelled) setState({ status: "loading" });
    });
    fetchAssetTrace(assetKind, assetId, {
      direction,
      depth,
      maxNodes,
      maxMs,
      locator,
      locatorRole,
    })
      .then((trace) => {
        if (!cancelled) setState({ status: "ready", trace });
      })
      .catch((err) => {
        if (!cancelled) {
          setState({
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load trace"),
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [
    assetKind,
    assetId,
    direction,
    depth,
    maxNodes,
    maxMs,
    locator,
    locatorRole,
  ]);

  return state;
}
