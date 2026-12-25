import { useEffect, useState } from "react";
import { apiFetch } from "@/api/client";
import { listAssetActivity } from "@/modules/activity/api";
import { fetchCustomFieldBundle } from "@/modules/custom-fields/api";
import {
  fetchAssetQuality,
  type AssetQualityResponse,
} from "@/modules/quality/api";
import type { AssetKind } from "@/modules/workspace/api";

export function useAssetActivityCount(
  assetKind: AssetKind,
  assetId: string | null | undefined,
): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!assetId) {
      queueMicrotask(() => setCount(null));
      return;
    }
    let cancelled = false;
    listAssetActivity(assetKind, assetId, { limit: 1 })
      .then((page) => {
        if (!cancelled) setCount(page.entries.length);
      })
      .catch(() => {
        if (!cancelled) setCount(null);
      });
    return () => {
      cancelled = true;
    };
  }, [assetKind, assetId]);
  return count;
}

export function useCustomFieldCount(
  projectId: string | undefined,
  assetKind: AssetKind,
  assetId: string | null | undefined,
): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    if (!projectId || !assetId) {
      queueMicrotask(() => setCount(null));
      return;
    }
    let cancelled = false;
    fetchCustomFieldBundle(projectId, assetKind, assetId)
      .then((bundle) => {
        if (!cancelled) setCount(bundle.fields.length);
      })
      .catch(() => {
        if (!cancelled) setCount(null);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, assetKind, assetId]);
  return count;
}

export function useQualityToolState(
  assetKind: AssetKind,
  assetId: string | null | undefined,
): AssetQualityResponse | null {
  const [state, setState] = useState<{
    assetKind: AssetKind;
    assetId: string;
    data: AssetQualityResponse;
  } | null>(null);
  useEffect(() => {
    if (!assetId) {
      queueMicrotask(() => setState(null));
      return;
    }
    let cancelled = false;
    fetchAssetQuality(assetKind, assetId)
      .then((data) => {
        if (!cancelled) setState({ assetKind, assetId, data });
      })
      .catch(() => {
        if (!cancelled) setState(null);
      });
    return () => {
      cancelled = true;
    };
  }, [assetKind, assetId]);
  if (!assetId) return null;
  return state?.assetKind === assetKind && state.assetId === assetId
    ? state.data
    : null;
}

interface GlossaryToolState {
  loaded: boolean;
  available: boolean;
  assignedCount: number;
  data: AssetTermsSummaryResponse | null;
}

interface StoredGlossaryToolState extends GlossaryToolState {
  assetKind: AssetKind;
  assetId: string;
}

export interface AssetTermSummary {
  id: string;
  project_id: string | null;
  parent_id: string | null;
  term: string;
  definition: string | null;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface AssetTermsSummaryResponse {
  assigned: AssetTermSummary[];
  available: AssetTermSummary[];
}

export function useGlossaryToolState(
  assetKind: AssetKind,
  assetId: string | null | undefined,
): GlossaryToolState {
  const [state, setState] = useState<StoredGlossaryToolState | null>(null);
  useEffect(() => {
    if (!assetId) {
      queueMicrotask(() => setState(null));
      return;
    }
    let cancelled = false;
    apiFetch<AssetTermsSummaryResponse>(`/assets/${assetKind}/${assetId}/terms`)
      .then((data) => {
        if (cancelled) return;
        setState({
          assetKind,
          assetId,
          loaded: true,
          available: data.assigned.length > 0 || data.available.length > 0,
          assignedCount: data.assigned.length,
          data,
        });
      })
      .catch(() => {
        if (!cancelled) setState(null);
      });
    return () => {
      cancelled = true;
    };
  }, [assetKind, assetId]);
  if (assetId && state?.assetKind === assetKind && state.assetId === assetId) {
    return state;
  }
  return { loaded: false, available: false, assignedCount: 0, data: null };
}
