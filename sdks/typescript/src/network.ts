/**
 * The packed network graph read.
 *
 * This is the one surface whose result is a binary buffer rather than JSON,
 * and the one that can legitimately answer "not yet": the projection behind
 * it is built asynchronously, so a caller asking for a graph that is still
 * being assembled gets `{ status: "preparing" }` and is expected to ask
 * again rather than to treat it as a failure.
 */

import type { BinaryTransport, ReadTransport, Query } from "./transport.js";

export class NetworkRequestError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "NetworkRequestError";
  }
}

export type GraphSpace = "projection" | "lnglat";

export interface GraphBounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface NetworkGraphOptions {
  includeLabels?: boolean;
  overview?: boolean;
  idsOnly?: boolean;
  maxNodes?: number;
  maxEdges?: number;
  space?: GraphSpace;
  /** Only meaningful when `space` is `lnglat`. */
  bounds?: GraphBounds;
  colorProperty?: string;
}

export interface OntologyGraphOptions {
  centerEntityIds: string[];
  compact?: boolean;
  layer?: "world" | "operational" | "all";
  hops?: number;
  maxNodes?: number;
  maxEdges?: number;
  relationshipTypes?: string[];
}

export interface DependencyRule {
  state: string;
  relationshipType: string;
  direction: "inbound" | "outbound";
  nextState: string;
  entityTypes?: string[];
}

export interface DependencyOptions {
  entityIds: string[];
  startState?: string;
  rules: DependencyRule[];
  layer?: "world" | "operational" | "all";
  maxNodes?: number;
  maxEdges?: number;
  maxHops?: number;
}

export interface DependencyResult {
  nodes: { id: string; entity_type: string }[];
  edges: {
    id: string;
    from_entity_id: string;
    to_entity_id: string;
    relationship_type: string;
  }[];
  states: Record<string, string[]>;
  complete: true;
  /** False when ontology records changed after the graph projection was built. Edges come from that
   * projection; a structural change (new entity-resolution revision or layout) is refused with 409 instead. */
  projection_fresh: boolean;
  projection_id: string;
  signature: string;
}

export type NetworkGraphResult =
  | {
      status: "ready";
      buffer: ArrayBuffer;
      projectionStatus: string | null;
      currentSignature: string | null;
      etag: string | null;
    }
  | { status: "preparing"; detail: unknown };

function invalid(message: string): never {
  throw new NetworkRequestError(message);
}

function options(
  value: unknown,
  name: string,
  allowed: string[],
): Record<string, unknown> {
  if (value == null) return {};
  if (typeof value !== "object" || Array.isArray(value))
    invalid(`${name} options must be an object.`);
  const object = value as Record<string, unknown>;
  for (const key of Object.keys(object)) {
    if (!allowed.includes(key)) invalid(`Unknown ${name} option: ${key}`);
  }
  return object;
}

function integer(
  value: unknown,
  name: string,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  if (value == null) return fallback;
  if (!Number.isInteger(value)) invalid(`${name} must be an integer.`);
  const number = value as number;
  if (number < minimum || number > maximum)
    invalid(`${name} must be between ${minimum} and ${maximum}.`);
  return number;
}

function optionalBoolean(value: unknown, name: string): boolean | undefined {
  if (value == null) return undefined;
  if (typeof value !== "boolean") invalid(`${name} must be a boolean.`);
  return value as boolean;
}

function boundsQuery(value: unknown): Query {
  const bounds = options(value, "bounds", ["minX", "minY", "maxX", "maxY"]);
  const numbers: Record<string, number> = {};
  for (const key of ["minX", "minY", "maxX", "maxY"] as const) {
    const item = bounds[key];
    if (typeof item !== "number" || !Number.isFinite(item))
      invalid(`bounds.${key} must be a finite number.`);
    numbers[key] = item;
  }
  return {
    min_x: numbers.minX,
    min_y: numbers.minY,
    max_x: numbers.maxX,
    max_y: numbers.maxY,
  };
}

export function createNetworkReads(
  transport: BinaryTransport & Partial<ReadTransport>,
  projectId: string,
) {
  if (typeof projectId !== "string" || !projectId)
    invalid("projectId is required.");

  return {
    async getOntologyDependencies(
      opts: DependencyOptions,
    ): Promise<DependencyResult> {
      const o = options(opts, "getOntologyDependencies", [
        "entityIds",
        "startState",
        "rules",
        "layer",
        "maxNodes",
        "maxEdges",
        "maxHops",
      ]);
      if (
        !Array.isArray(o.entityIds) ||
        !o.entityIds.length ||
        o.entityIds.length > 32 ||
        o.entityIds.some(
          (id) =>
            typeof id !== "string" ||
            !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id),
        )
      )
        invalid("entityIds must contain 1 to 32 entity UUIDs.");
      if (!Array.isArray(o.rules) || !o.rules.length || o.rules.length > 64)
        invalid("rules must contain 1 to 64 typed traversal rules.");
      const name = (value: unknown, maximum = 64): string => {
        if (
          typeof value !== "string" ||
          !value.length ||
          value.length > maximum
        )
          invalid("Invalid traversal name.");
        return value as string;
      };
      const rules = o.rules.map((raw) => {
        const r = options(raw, "rule", [
          "state",
          "relationshipType",
          "direction",
          "nextState",
          "entityTypes",
        ]);
        if (r.direction !== "inbound" && r.direction !== "outbound")
          invalid("Rule direction must be inbound or outbound.");
        if (
          r.entityTypes !== undefined &&
          (!Array.isArray(r.entityTypes) || r.entityTypes.length > 16)
        )
          invalid("entityTypes must contain at most 16 names.");
        return {
          state: name(r.state),
          relationship_type: name(r.relationshipType, 200),
          direction: r.direction,
          next_state: name(r.nextState),
          entity_types: ((r.entityTypes || []) as unknown[]).map((v) =>
            name(v, 200),
          ),
        };
      });
      const layer = o.layer ?? "all";
      if (!["world", "operational", "all"].includes(String(layer)))
        invalid("Invalid dependency layer.");
      if (!transport.post)
        invalid("This transport does not support dependency reads.");
      const result = (await transport.post(
        "/ontology/dependencies",
        { project_id: projectId },
        {
          entity_ids: o.entityIds,
          start_state: name(o.startState ?? "root"),
          rules,
          layer,
          max_nodes: integer(o.maxNodes, "maxNodes", 5000, 1, 10000),
          max_edges: integer(o.maxEdges, "maxEdges", 10000, 1, 20000),
          max_hops: integer(o.maxHops, "maxHops", 24, 1, 32),
        },
        { read: true },
      )) as DependencyResult;
      if (
        !result ||
        result.complete !== true ||
        !Array.isArray(result.nodes) ||
        !Array.isArray(result.edges)
      )
        invalid("Incomplete dependency result.");
      return result;
    },
    async getOntologyGraph(opts: OntologyGraphOptions): Promise<unknown> {
      const o = options(opts, "getOntologyGraph", [
        "centerEntityIds",
        "compact",
        "layer",
        "hops",
        "maxNodes",
        "maxEdges",
        "relationshipTypes",
      ]);
      if (
        !Array.isArray(o.centerEntityIds) ||
        o.centerEntityIds.length === 0 ||
        o.centerEntityIds.length > 32 ||
        o.centerEntityIds.some(
          (id) =>
            typeof id !== "string" ||
            !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id),
        )
      )
        invalid("centerEntityIds must contain 1 to 32 entity UUIDs.");
      const layer = o.layer ?? "world";
      if (!["world", "operational", "all"].includes(String(layer)))
        invalid("layer must be world, operational or all.");
      if (
        o.relationshipTypes !== undefined &&
        (!Array.isArray(o.relationshipTypes) ||
          o.relationshipTypes.length > 32 ||
          o.relationshipTypes.some(
            (value) =>
              typeof value !== "string" ||
              value.length === 0 ||
              value.length > 200,
          ))
      )
        invalid(
          "relationshipTypes must contain at most 32 relationship names.",
        );
      if (!transport.get)
        invalid("This transport does not support JSON graph reads.");
      return transport.get("/network/graph", {
        project_id: projectId,
        center_entity_id: o.centerEntityIds as string[],
        compact: optionalBoolean(o.compact, "compact") ?? true,
        include_totals: false,
        layer: String(layer),
        ...(o.relationshipTypes
          ? { relationship_types: o.relationshipTypes as string[] }
          : {}),
        hops: integer(o.hops, "hops", 1, 1, 3),
        max_nodes: integer(o.maxNodes, "maxNodes", 5_000, 1, 50_000),
        max_edges: integer(o.maxEdges, "maxEdges", 10_000, 1, 100_000),
      });
    },
    async getNetworkGraph(
      opts: NetworkGraphOptions = {},
    ): Promise<NetworkGraphResult> {
      const o = options(opts, "getNetworkGraph", [
        "includeLabels",
        "overview",
        "idsOnly",
        "maxNodes",
        "maxEdges",
        "space",
        "bounds",
        "colorProperty",
      ]);
      const space = o.space ?? "projection";
      if (space !== "projection" && space !== "lnglat")
        invalid("space must be projection or lnglat.");
      if (space !== "lnglat" && o.bounds != null)
        invalid("bounds is only valid when space is lnglat.");
      if (o.colorProperty != null && typeof o.colorProperty !== "string")
        invalid("colorProperty must be a string.");

      const flags: Query = {};
      for (const [option, parameter] of [
        ["includeLabels", "include_labels"],
        ["overview", "overview"],
        ["idsOnly", "ids_only"],
      ] as const) {
        const value = optionalBoolean(o[option], option);
        if (value !== undefined) flags[parameter] = value;
      }

      const response = await transport.getBinary("/network/graph/binary", {
        project_id: projectId,
        ...flags,
        max_nodes: integer(o.maxNodes, "maxNodes", 25_000, 1, 50_000),
        max_edges: integer(o.maxEdges, "maxEdges", 50_000, 1, 100_000),
        space,
        ...(o.colorProperty == null
          ? {}
          : { color_property: o.colorProperty as string }),
        ...(space === "lnglat" && o.bounds != null
          ? boundsQuery(o.bounds)
          : {}),
      });

      if (response.status === 202) {
        // The body is a JSON detail describing build progress. A projection
        // that is mid-write can answer 202 with a non-JSON body, so a parse
        // failure degrades to "no detail" rather than to an error: the
        // caller's correct action is the same either way, which is to retry.
        let detail: unknown = null;
        try {
          detail = JSON.parse(new TextDecoder().decode(response.buffer));
        } catch {
          detail = null;
        }
        return { status: "preparing", detail };
      }

      return {
        status: "ready",
        buffer: response.buffer,
        projectionStatus:
          response.headers["x-lodge-network-graph-projection-status"] ?? null,
        currentSignature:
          response.headers["x-lodge-network-graph-current-signature"] ?? null,
        etag: response.headers["etag"] ?? null,
      };
    },
  };
}

export type NetworkReads = ReturnType<typeof createNetworkReads>;
