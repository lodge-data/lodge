import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/api/client";
import { apiContextScope } from "@/api/readScope";
import { defineText, type LocalizedText } from "@/lib/i18n";

export interface EntityTypeFacet {
  name: string;
  count: number | null;
  display_name?: string | null;
  icon?: string | null;
  color?: string | null;
}

export interface EntityPropertyFacet {
  key: string;
  value_type: string;
  count?: number;
  top_values?: { value: string; count: number }[];
  min?: number | string | null;
  max?: number | string | null;
  /** The aggregate for this property timed out server-side: no count/min/max/
   *  top_values are available yet. Render a still-computing state, never an
   *  empty vocabulary (see facets.py project_property_facets). */
  pending?: boolean;
}

interface EntityFacetsResponse {
  entity_types: EntityTypeFacet[];
  filterable_properties: EntityPropertyFacet[];
  filter_format: string;
  /** True when at least one requested property's aggregate timed out. */
  partial?: boolean;
  /** Present when the response was served from the precomputed cache
   *  ("cache") rather than computed live ("live"). */
  source?: "cache" | "live";
  /** ISO timestamp of the oldest cached row actually served, when
   *  source === "cache". */
  as_of?: string | null;
}

export type FacetsState =
  | { status: "idle" }
  | { status: "ready"; facets: EntityFacetsResponse }
  | { status: "error"; message: LocalizedText };

export type PropertyDetailState =
  | { status: "loading" }
  | { status: "ready"; facet: EntityPropertyFacet | null }
  | { status: "error"; message: LocalizedText };

interface FacetOptions {
  includeAll?: boolean;
  includeProperties?: boolean;
  includeTypeCounts?: boolean;
  refreshToken?: string | number;
}

export function entityFacetSchemaPath(
  projectId: string,
  options: FacetOptions = {},
): string {
  const params = new URLSearchParams({
    project_id: projectId,
    include_property_stats: "false",
  });
  if (options.includeAll) params.set("include_all", "true");
  if (options.includeProperties === false)
    params.set("include_properties", "false");
  if (options.includeTypeCounts === false)
    params.set("include_type_counts", "false");
  return `/ontology/entities/facets?${params}`;
}

export function entityFacetDetailPath(
  projectId: string,
  propertyKey: string,
): string {
  const params = new URLSearchParams({
    project_id: projectId,
    property_key: propertyKey,
    include_entity_types: "false",
  });
  return `/ontology/entities/facets?${params}`;
}

export function useWorkspaceEntityFacets(
  projectId: string | undefined,
  shouldLoad: boolean,
  activeKey: string,
  {
    includeAll = false,
    includeProperties = true,
    includeTypeCounts = true,
    refreshToken = 0,
  }: FacetOptions = {},
) {
  // Context scope: an unrelated write must not reload filters already shown.
  const scope = apiContextScope();
  const key = `${scope}:${projectId}:${includeAll}:${includeProperties}:${includeTypeCounts}:${refreshToken}`;
  const [result, setResult] = useState<{
    key: string;
    state: FacetsState;
  }>({ key, state: { status: "idle" } });
  const state: FacetsState =
    result.key === key ? result.state : { status: "idle" };
  const [retryToken, setRetryToken] = useState(0);
  const [propertyRetryToken, setPropertyRetryToken] = useState(0);
  const [propertyDetail, setPropertyDetail] = useState<{
    key: string;
    state: PropertyDetailState;
  } | null>(null);
  const loadedKeyRef = useRef<string | null>(null);
  const loadingKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!projectId || !shouldLoad) return;
    if (loadedKeyRef.current === key) return;
    if (loadingKeyRef.current === key) return;
    loadingKeyRef.current = key;
    setResult({ key, state: { status: "idle" } });
    const controller = new AbortController();
    apiFetch<EntityFacetsResponse>(
      entityFacetSchemaPath(projectId, {
        includeAll,
        includeProperties,
        includeTypeCounts,
      }),
      {
        signal: controller.signal,
      },
    )
      .then((facets) => {
        if (controller.signal.aborted) return;
        if (loadingKeyRef.current === key) {
          loadingKeyRef.current = null;
        }
        loadedKeyRef.current = key;
        setResult({ key, state: { status: "ready", facets } });
      })
      .catch((err: unknown) => {
        if (loadingKeyRef.current === key) {
          loadingKeyRef.current = null;
        }
        if (controller.signal.aborted) return;
        loadedKeyRef.current = null;
        setResult({
          key,
          state: {
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load entity filters"),
          },
        });
      });
    return () => {
      controller.abort();
      if (loadingKeyRef.current === key) {
        loadingKeyRef.current = null;
      }
    };
  }, [
    key,
    projectId,
    shouldLoad,
    retryToken,
    includeAll,
    includeProperties,
    includeTypeCounts,
  ]);

  const detailKey =
    projectId && activeKey ? `${scope}:${projectId}:${activeKey}` : "";
  const activeDetail =
    detailKey && propertyDetail?.key === detailKey
      ? propertyDetail.state
      : undefined;

  useEffect(() => {
    if (!projectId || !activeKey || !detailKey) return;
    const controller = new AbortController();
    setPropertyDetail({ key: detailKey, state: { status: "loading" } });
    apiFetch<EntityFacetsResponse>(
      entityFacetDetailPath(projectId, activeKey),
      {
        signal: controller.signal,
      },
    )
      .then((response) => {
        if (controller.signal.aborted) return;
        setPropertyDetail({
          key: detailKey,
          state: {
            status: "ready",
            facet:
              response.filterable_properties.find(
                (candidate) => candidate.key === activeKey,
              ) ?? null,
          },
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setPropertyDetail({
          key: detailKey,
          state: {
            status: "error",
            message:
              err instanceof Error
                ? err.message
                : defineText("Failed to load property values"),
          },
        });
      });
    return () => controller.abort();
  }, [activeKey, detailKey, projectId, propertyRetryToken]);

  return {
    state,
    activeDetail,
    retryFacets: () => {
      loadedKeyRef.current = null;
      setResult({ key, state: { status: "idle" } });
      setRetryToken((token) => token + 1);
    },
    retryActiveProperty: () => {
      if (!detailKey) return;
      setPropertyRetryToken((token) => token + 1);
    },
  };
}
