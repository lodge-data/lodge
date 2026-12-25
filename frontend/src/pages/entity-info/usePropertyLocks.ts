import { useCallback } from "react";

import { useAssetFetch } from "@/modules/asset-info/useAssetFetch";

import type { PropertySource } from "./entityFactsModel";

export interface PropertySourcesResponse {
  properties: Record<string, PropertySource[]>;
  complete: boolean;
  /** Why each source-backed property cannot be edited in Lodge now. */
  locked?: Record<string, string>;
  /** Where each property's saved edits go once Lodge may edit the source. */
  /** ``null`` is an edit whose column is still to be picked. */
  waiting?: Record<string, (string | null)[]>;
}

/** The entity's property sources and, per property, why it cannot be edited. */
export function usePropertySources(entityId: string) {
  return useAssetFetch<PropertySourcesResponse>(
    `/ontology/entities/${entityId}/property-sources`,
  );
}

export function propertyLocks(
  state: ReturnType<typeof usePropertySources>,
): Record<string, string> {
  return state.status === "ready" ? (state.data.locked ?? {}) : {};
}

export function propertyWaiting(
  state: ReturnType<typeof usePropertySources>,
): Record<string, (string | null)[]> {
  return state.status === "ready" ? (state.data.waiting ?? {}) : {};
}

/** ``onSaved`` that also rereads the sources: a saved edit may now wait for one. */
export function useSavedWithSources(
  state: ReturnType<typeof usePropertySources>,
  onSaved: () => void | Promise<void>,
) {
  const { refetch } = state;
  return useCallback(async () => {
    refetch();
    await onSaved();
  }, [refetch, onSaved]);
}
