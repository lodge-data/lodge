/**
 * Ontology reads, one module for every Lodge client.
 *
 * This runtime is self-contained on purpose: the App Workspace compiler inlines
 * it into the sandbox's `@lodge/sdk`, and the published package exposes it as
 * `client.ontology(projectId)`. The same functions, options and result
 * shapes run in both places; only the transport differs. Code written
 * against the workspace module moves to an external app by swapping the
 * import for `createClient(...).ontology(projectId)`.
 * Type-only imports are erased by that compiler and add no sandbox dependency.
 */

import type * as Types from "./ontology_types.js";
export type * from "./ontology_types.js";
export type * from "./ontology_catalog_types.js";
import {
  historySummaryRequest,
  summaryDecoder,
} from "./ontology_summary.js";
import {
  DEFAULT_SUMMARY_RETRY,
  retrySummaryRead,
  type SummaryRetryPolicy,
} from "./summary_retry.js";
import { createOntologyComputedValueReads } from "./ontology_computed_values.js";
import { createOntologyEntityReads } from "./ontology_entity_reads.js";
import { createOntologyTimeSeriesReads } from "./ontology_timeseries_reads.js";

/** A sandboxed app never sees its project id; the host substitutes this. */
export const CURRENT_PROJECT = "current";

export class OntologyRequestError extends Error {}

const UUID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
function invalid(message: string): never {
  throw new OntologyRequestError(message);
}
function options<T extends object>(
  value: T | undefined,
  method: string,
  allowed: readonly (keyof T & string)[],
): T {
  if (value == null) return {} as T;
  if (typeof value !== "object" || Array.isArray(value))
    invalid(`${method} options must be an object.`);
  const known = new Set<string>(allowed);
  for (const key of Object.keys(value))
    if (!known.has(key)) invalid(`Unknown ${method} option: ${key}`);
  return value;
}
function uuid(value: unknown, name: string): string {
  if (typeof value !== "string" || !UUID.test(value))
    invalid(`${name} must be a UUID.`);
  return value;
}
function uuidList(value: unknown, name: string): string[] {
  if (!Array.isArray(value) || value.length === 0) {
    invalid(`${name} must contain at least one UUID.`);
  }
  return value.map((item) => uuid(item, name));
}
function text(value: unknown, name: string): string | undefined {
  if (value == null || value === "") return undefined;
  if (typeof value !== "string") invalid(`${name} must be a string.`);
  return value;
}
function strings(value: unknown, name: string): string[] {
  if (value == null) return [];
  if (!Array.isArray(value)) invalid(`${name} must be a list of strings.`);
  return value.map((item) => {
    if (typeof item !== "string" || !item)
      invalid(`Each ${name} value must be a non-empty string.`);
    return item;
  });
}
function integer(
  value: unknown,
  name: string,
  fallback: number,
  minimum: number,
): number {
  if (value == null) return fallback;
  // Shape check only; the server owns the upper bounds and answers 422.
  if (!Number.isInteger(value) || (value as number) < minimum) {
    invalid(`${name} must be an integer of at least ${minimum}.`);
  }
  return value as number;
}
function bool(value: unknown, name: string): boolean | undefined {
  if (value == null) return undefined;
  if (typeof value !== "boolean") invalid(`${name} must be a boolean.`);
  return value;
}
function isoDate(value: unknown, name: string): string {
  const date = text(value, name);
  if (!date || !Number.isFinite(Date.parse(date)))
    invalid(`${name} must be an ISO 8601 date.`);
  return date;
}
function optionalIsoDate(value: unknown, name: string): string | undefined {
  return value == null ? undefined : isoDate(value, name);
}
function view(value: unknown): Types.EntityView | undefined {
  if (value == null) return undefined;
  if (value !== "full" && value !== "summary")
    invalid("view must be full or summary.");
  return value;
}
function page<T>(items: T[], limit: number, offset: number): Types.Page<T> {
  const hasMore = items.length > limit;
  return {
    items: items.slice(0, limit),
    limit,
    offset,
    hasMore,
    nextOffset: hasMore ? offset + limit : null,
  };
}
function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object"
    ? (value as Record<string, unknown>)
    : {};
}

export interface OntologyReadsRuntime {
  /** Overrides how summary reads retry a retryable refusal (tests, tuning). */
  summaryRetry?: Partial<SummaryRetryPolicy>;
}

export function createOntologyReads(
  transport: Types.OntologyTransport,
  projectId: string,
  runtime: OntologyReadsRuntime = {},
) {
  if (typeof projectId !== "string" || !projectId)
    invalid("projectId is required.");
  const scoped = (query: Types.Query = {}): Types.Query => ({
    project_id: projectId,
    ...query,
  });
  const entityPath = (entityId: string, suffix = "") =>
    `/ontology/entities/${encodeURIComponent(entityId)}${suffix}`;
  let activeSummaries = 0;
  const summaryWaiters: (() => void)[] = [];
  const retryPolicy: SummaryRetryPolicy = {
    ...DEFAULT_SUMMARY_RETRY,
    ...runtime.summaryRetry,
  };
  // The retry sits outside the slot: a read waiting out a projection's first
  // build must not hold one of the two summary slots for the whole wait.
  const summaryRead = <T>(read: () => Promise<T>): Promise<T> =>
    retrySummaryRead(() => slottedSummaryRead(read), retryPolicy);
  async function slottedSummaryRead<T>(read: () => Promise<T>): Promise<T> {
    if (activeSummaries >= 2) {
      if (summaryWaiters.length >= 128)
        invalid(
          "Too many queued ontology summary reads; await existing reads before requesting more.",
        );
      await new Promise<void>((resolve) => summaryWaiters.push(resolve));
    } else {
      activeSummaries++;
    }
    try {
      return await read();
    } finally {
      const next = summaryWaiters.shift();
      if (next) next();
      else activeSummaries--;
    }
  }
  return {
    ...createOntologyEntityReads({
      transport,
      projectId,
      scoped,
      record,
      invalid,
      options,
      uuid,
      uuidList,
      text,
      strings,
      integer,
      bool,
      optionalIsoDate,
      view,
    }),
    ...createOntologyComputedValueReads({
      transport,
      scoped,
      record,
      options,
      uuid,
      text,
    }),

    async listRelationships(
      opts: Types.ListRelationshipsOptions = {},
    ): Promise<Types.Page<Types.RelationshipRecord>> {
      const o = options(opts, "listRelationships", [
        "relationshipType",
        "limit",
        "offset",
      ]);
      const limit = integer(o.limit, "limit", 50, 1);
      const offset = integer(o.offset, "offset", 0, 0);
      const items = await transport.get(
        "/ontology/relationships",
        scoped({
          relationship_type: text(o.relationshipType, "relationshipType"),
          limit: limit + 1,
          offset,
        }),
      );
      return page(
        Array.isArray(items) ? (items as Types.RelationshipRecord[]) : [],
        limit,
        offset,
      );
    },

    async listEntityRelationships(
      entityId: string,
      opts: Types.EntityRelationshipsOptions = {},
    ): Promise<Types.EntityRelationshipPage> {
      const o = options(opts, "listEntityRelationships", [
        "relationshipType",
        "validAt",
        "validFrom",
        "validTo",
        "limit",
        "offset",
      ]);
      const limit = integer(o.limit, "limit", 250, 1);
      const offset = integer(o.offset, "offset", 0, 0);
      const result = record(
        await transport.get(
          entityPath(uuid(entityId, "entityId"), "/relationships"),
          scoped({
            relationship_type: text(o.relationshipType, "relationshipType"),
            valid_at: optionalIsoDate(o.validAt, "validAt"),
            valid_from: optionalIsoDate(o.validFrom, "validFrom"),
            valid_to: optionalIsoDate(o.validTo, "validTo"),
            limit,
            offset,
          }),
        ),
      );
      const items = (result.relationships as Types.RelationshipRecord[]) ?? [];
      const window = record(result.relationships_window);
      const hasMore = window.has_more === true;
      return {
        items,
        total: typeof window.total === "number" ? window.total : items.length,
        validAt: typeof result.valid_at === "string" ? result.valid_at : null,
        validFrom:
          typeof result.valid_from === "string" ? result.valid_from : null,
        validTo: typeof result.valid_to === "string" ? result.valid_to : null,
        limit,
        offset,
        hasMore,
        nextOffset: hasMore ? offset + items.length : null,
      };
    },

    async getEntitiesRelationships(
      entityIds: string[],
      opts: Types.EntitiesRelationshipsOptions = {},
    ): Promise<Types.EntityRelationshipsBatch> {
      const o = options(opts, "getEntitiesRelationships", [
        "view",
        "relationshipType",
        "validAt",
        "validFrom",
        "validTo",
        "limitPerEntity",
      ]);
      const result = record(
        await transport.post(
          "/ontology/entities/relationships/batch",
          scoped(),
          {
            entity_ids: uuidList(entityIds, "entityIds"),
            view: view(o.view) ?? "full",
            relationship_type:
              text(o.relationshipType, "relationshipType") ?? null,
            valid_at: optionalIsoDate(o.validAt, "validAt") ?? null,
            valid_from: optionalIsoDate(o.validFrom, "validFrom") ?? null,
            valid_to: optionalIsoDate(o.validTo, "validTo") ?? null,
            limit_per_entity: integer(
              o.limitPerEntity,
              "limitPerEntity",
              50,
              1,
            ),
          },
          { read: true },
        ),
      );
      const items = Array.isArray(result.items) ? result.items : [];
      return {
        validAt: typeof result.valid_at === "string" ? result.valid_at : null,
        validFrom:
          typeof result.valid_from === "string" ? result.valid_from : null,
        validTo: typeof result.valid_to === "string" ? result.valid_to : null,
        items: items.map((raw) => {
          const item = record(raw);
          const window = record(item.relationships_window);
          return {
            entityId: String(item.entity_id),
            items: (item.relationships as Types.RelationshipRecord[]) ?? [],
            total: typeof window.total === "number" ? window.total : 0,
            hasMore: window.has_more === true,
          };
        }),
      };
    },

    async listOperationalObjects(
      opts: Types.OperationalObjectsOptions = {},
    ): Promise<
      Types.Page<Record<string, unknown>> & {
        objectTypes: unknown[];
        total: number | null;
      }
    > {
      const o = options(opts, "listOperationalObjects", [
        "entityType",
        "query",
        "limit",
        "offset",
        "includeTypeCounts",
        "includeRelated",
        "includeLatestRun",
      ]);
      const limit = integer(o.limit, "limit", 200, 1);
      const offset = integer(o.offset, "offset", 0, 0);
      const result = record(
        await transport.get(
          "/ontology/operational-runtime",
          scoped({
            entity_type: text(o.entityType, "entityType"),
            query: text(o.query, "query"),
            limit,
            offset,
            include_type_counts: bool(o.includeTypeCounts, "includeTypeCounts"),
            include_related: bool(o.includeRelated, "includeRelated"),
            include_latest_run: bool(o.includeLatestRun, "includeLatestRun"),
          }),
        ),
      );
      return {
        items: (result.objects as Record<string, unknown>[]) ?? [],
        objectTypes: Array.isArray(result.object_types)
          ? result.object_types
          : [],
        limit,
        offset,
        hasMore: result.has_more === true,
        nextOffset:
          typeof result.next_offset === "number" ? result.next_offset : null,
        total: typeof result.total === "number" ? result.total : null,
      };
    },

    getEntity(
      entityId: string,
      opts: Types.GetEntityOptions = {},
    ): Promise<Types.EntityRecord> {
      const o = options(opts, "getEntity", [
        "resolvedProjectId",
        "relationshipLimit",
        "facetDepth",
        "facetLimit",
      ]);
      return transport.get(
        entityPath(uuid(entityId, "entityId")),
        scoped({
          resolved_project_id: o.resolvedProjectId === undefined ? undefined : uuid(o.resolvedProjectId, "resolvedProjectId"),
          relationship_limit: integer(
            o.relationshipLimit,
            "relationshipLimit",
            250,
            1,
          ),
          facet_depth: integer(o.facetDepth, "facetDepth", 4, 1),
          facet_limit: integer(o.facetLimit, "facetLimit", 200, 1),
        }),
      ) as Promise<Types.EntityRecord>;
    },

    getEntityFacets(opts: Types.EntityFacetsOptions = {}): Promise<unknown> {
      const o = options(opts, "getEntityFacets", [
        "includeAll",
        "topValuesLimit",
        "includePropertyStats",
        "includeProperties",
      ]);
      return transport.get(
        "/ontology/entities/facets",
        scoped({
          include_all: bool(o.includeAll, "includeAll"),
          top_values_limit:
            o.topValuesLimit == null
              ? undefined
              : integer(o.topValuesLimit, "topValuesLimit", 10, 1),
          include_property_stats: bool(o.includePropertyStats, "includePropertyStats"),
          include_properties: bool(o.includeProperties, "includeProperties"),
        }),
      );
    },

    listPropertyValues(opts: Types.PropertyValuesOptions): Promise<unknown> {
      const o = options(opts, "listPropertyValues", [
        "key",
        "query",
        "limit",
        "offset",
      ]);
      const key = text(o.key, "key");
      if (!key) invalid("key is required.");
      return transport.get(
        "/ontology/entities/property-values",
        scoped({
          key,
          q: text(o.query, "query"),
          limit: integer(o.limit, "limit", 50, 1),
          offset: integer(o.offset, "offset", 0, 0),
        }),
      );
    },

    ...createOntologyTimeSeriesReads({
      transport,
      scoped,
      entityPath,
      record,
      invalid,
      options,
      uuid,
      uuidList,
      text,
      strings,
      integer,
      bool,
      isoDate,
      view,
      historySummaryRequest,
      summaryDecoder,
      summaryRead,
    }),

    getEntityLifecycle(
      entityId: string,
      opts: Types.LifecycleOptions = {},
    ): Promise<unknown> {
      const o = options(opts, "getEntityLifecycle", ["historyLimit"]);
      return transport.get(
        entityPath(uuid(entityId, "entityId"), "/lifecycle"),
        scoped({
          history_limit: integer(o.historyLimit, "historyLimit", 50, 1),
        }),
      );
    },
  };
}

export type OntologyReads = ReturnType<typeof createOntologyReads>;
