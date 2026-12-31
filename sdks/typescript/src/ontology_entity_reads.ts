import type * as CatalogTypes from "./ontology_catalog_types.js";
import type * as Types from "./ontology_types.js";

type Invalid = (message: string) => never;
type Options = <T extends object>(
  value: T | undefined,
  method: string,
  allowed: readonly (keyof T & string)[],
) => T;

/** Lodge returns at most this many records a page with every property on them. */
const MAX_FULL_PAGE = 200;
/** The largest page Lodge accepts; a larger limit is refused, never cut short. */
const MAX_PAGE = 10_000;

type EntityReadDependencies = {
  transport: Types.OntologyTransport;
  projectId: string;
  scoped: (query?: Types.Query) => Types.Query;
  record: (value: unknown) => Record<string, unknown>;
  invalid: Invalid;
  options: Options;
  uuid: (value: unknown, name: string) => string;
  uuidList: (value: unknown, name: string) => string[];
  text: (value: unknown, name: string) => string | undefined;
  strings: (value: unknown, name: string) => string[];
  integer: (
    value: unknown,
    name: string,
    fallback: number,
    minimum: number,
  ) => number;
  bool: (value: unknown, name: string) => boolean | undefined;
  optionalIsoDate: (value: unknown, name: string) => string | undefined;
  view: (value: unknown) => Types.EntityView | undefined;
};

export function createOntologyEntityReads({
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
}: EntityReadDependencies) {
  async function readEntities(
    method: string,
    entityIds: string[],
    opts: Types.GetEntitiesOptions,
  ): Promise<Types.ResolvedEntities> {
    const o = options(opts, method, ["fields", "view", "includeAll"]);
    const result = record(
      await transport.post("/ontology/entities/batch", scoped(), {
        entity_ids: uuidList(entityIds, "entityIds"),
        fields: strings(o.fields, "fields"),
        view: view(o.view) ?? "full",
        include_all: bool(o.includeAll, "includeAll") ?? false,
      }, { read: true }),
    );
    const refs = Array.isArray(result.refs) ? result.refs : [];
    const optional = (value: unknown) =>
      typeof value === "string" ? value : null;
    return {
      items: (result.items as Types.EntityRecord[]) ?? [],
      refs: refs.map((raw) => {
        const ref = record(raw);
        return {
          requestedId: String(ref.requested_id),
          status: ref.status as Types.EntityRef["status"],
          entityId: optional(ref.entity_id),
          reason: optional(ref.reason),
          successorId: optional(ref.successor_id),
          deletedAt: optional(ref.deleted_at),
        };
      }),
    };
  }

  return {
    /**
     * The project's entity types with their property definitions. With
     * `withEditLocks`, each property Lodge cannot edit now carries
     * `read_only_reason` (a computed column, a record of a past event, or a
     * setting to review): show it read-only with that reason, because saving
     * it would be refused. An edit waiting only on a permission is queued.
     */
    async listEntityTypes(options: { withEditLocks?: boolean } = {}): Promise<unknown[]> {
      const withEditLocks = bool(options.withEditLocks, "withEditLocks") ?? false;
      const result = record(
        await transport.get(
          `/projects/${encodeURIComponent(projectId)}/ontology/effective`,
          withEditLocks ? { with_edit_locks: true } : {},
        ),
      );
      return Array.isArray(result.entity_types) ? result.entity_types : [];
    },

    /**
     * The entity and relationship types of every project the caller can read,
     * grouped by owning project, with property definitions and live entity
     * counts. Read another project's types and records in place by passing its
     * id to the entity reads; nothing is imported.
     */
    async getOntologyCatalog(): Promise<CatalogTypes.OntologyCatalog> {
      const result = record(await transport.get("/ontology/catalog", {}));
      const rows = (value: unknown): Record<string, unknown>[] =>
        Array.isArray(value) ? value.map((row) => record(row)) : [];
      const optional = (value: unknown) =>
        typeof value === "string" ? value : null;
      return {
        projects: rows(result.projects).map((project) => ({
          projectId: String(project.project_id),
          projectName: String(project.project_name),
          entityTypes: rows(project.entity_types).map((row) => ({
            id: String(row.id),
            name: String(row.name),
            displayName: String(row.display_name),
            description: optional(row.description),
            stratum: String(row.stratum),
            parentType: optional(row.parent_type),
            deprecated: row.deprecated === true,
            properties: rows(row.properties),
            entityCount:
              typeof row.entity_count === "number" ? row.entity_count : null,
          })),
          relationshipTypes: rows(project.relationship_types).map((row) => ({
            id: String(row.id),
            name: String(row.name),
            displayName: String(row.display_name),
            description: optional(row.description),
            fromEntityType: String(row.from_entity_type),
            toEntityType: String(row.to_entity_type),
            cardinality: String(row.cardinality),
            deprecated: row.deprecated === true,
            properties: rows(row.properties),
          })),
        })),
      };
    },

    async listEntities(
      opts: Types.ListEntitiesOptions = {},
    ): Promise<Types.EntityPage> {
      const o = options(opts, "listEntities", [
        "entityType",
        "search",
        "relationshipType",
        "relationshipDirection",
        "relatedEntityType",
        "relatedEntityIds",
        "relatedProp",
        "validAt",
        "validFrom",
        "validTo",
        "prop",
        "orderBy",
        "fields",
        "view",
        "snapshotAsOf",
        "snapshotFields",
        "relationshipLimit",
        "limit",
        "cursor",
        "offset",
        "includeAll",
        "includeTotal",
      ]);
      const fields = strings(o.fields, "fields");
      const snapshotAsOf = optionalIsoDate(o.snapshotAsOf, "snapshotAsOf");
      const snapshotFields = strings(o.snapshotFields, "snapshotFields");
      if (snapshotFields.length && !snapshotAsOf)
        invalid("snapshotFields requires snapshotAsOf.");
      if (snapshotAsOf && (!fields.length || o.view === "summary"))
        invalid("snapshotAsOf requires fields and view=full.");
      if (
        snapshotAsOf &&
        o.snapshotFields !== undefined &&
        !snapshotFields.length
      )
        invalid("snapshotFields must contain at least one field.");
      const limit = integer(o.limit, "limit", 50, 1);
      const offset = integer(o.offset, "offset", 0, 0);
      const cursor = text(o.cursor, "cursor");
      if (cursor && offset) invalid("cursor and offset cannot be combined.");
      const direction = text(o.relationshipDirection, "relationshipDirection");
      if (direction && direction !== "outgoing" && direction !== "incoming")
        invalid("relationshipDirection must be outgoing or incoming.");
      const query = scoped({
        entity_type: text(o.entityType, "entityType"),
        search: text(o.search, "search"),
        relationship_type: text(o.relationshipType, "relationshipType"),
        relationship_direction: direction,
        related_entity_type: text(o.relatedEntityType, "relatedEntityType"),
        related_prop: strings(o.relatedProp, "relatedProp"),
        valid_at: optionalIsoDate(o.validAt, "validAt"),
        valid_from: optionalIsoDate(o.validFrom, "validFrom"),
        valid_to: optionalIsoDate(o.validTo, "validTo"),
        prop: strings(o.prop, "prop"),
        order_by: text(o.orderBy, "orderBy"),
        fields,
        snapshot_as_of: snapshotAsOf,
        snapshot_fields: snapshotFields,
        relationship_limit:
          o.relationshipLimit === undefined
            ? undefined
            : integer(o.relationshipLimit, "relationshipLimit", 0, 0),
        limit,
        cursor,
        offset: offset || undefined,
        include_all: bool(o.includeAll, "includeAll"),
        include_total: bool(o.includeTotal, "includeTotal"),
        view: view(o.view),
      });
      const cohort =
        o.relatedEntityIds === undefined
          ? undefined
          : strings(o.relatedEntityIds, "relatedEntityIds").map((id) =>
              uuid(id, "relatedEntityIds"),
            );
      if (cohort !== undefined && !query.relationship_type)
        invalid("relatedEntityIds requires relationshipType.");
      const readPage = async (page: Types.Query) =>
        record(
          await (cohort === undefined
            ? transport.get("/ontology/entities/page", page)
            : transport.post("/ontology/entities/page", page, {
                entity_ids: cohort,
              }, { read: true })),
        );
      // Without `fields` every property comes back, and Lodge sends those in
      // smaller pages. Read as many as the caller asked for.
      const inParts =
        !fields.length &&
        query.view !== "summary" &&
        limit > MAX_FULL_PAGE &&
        limit <= MAX_PAGE;
      let result = await readPage(
        inParts ? { ...query, limit: MAX_FULL_PAGE } : query,
      );
      const total = result.total;
      const items = [...((result.items as Types.EntityRecord[]) ?? [])];
      while (
        inParts &&
        items.length < limit &&
        result.has_more === true &&
        typeof result.next_cursor === "string"
      ) {
        result = await readPage({
          ...query,
          limit: Math.min(MAX_FULL_PAGE, limit - items.length),
          cursor: result.next_cursor,
          offset: undefined,
          include_total: undefined,
        });
        items.push(...((result.items as Types.EntityRecord[]) ?? []));
      }
      const hasMore = result.has_more === true;
      const effectiveLimit = inParts
        ? limit
        : Number(result.effective_limit ?? result.limit ?? limit);
      return {
        items,
        limit: effectiveLimit,
        requestedLimit: inParts
          ? limit
          : Number(result.requested_limit ?? limit),
        effectiveLimit,
        offset,
        hasMore,
        nextCursor:
          typeof result.next_cursor === "string" ? result.next_cursor : null,
        nextOffset: hasMore && !cursor ? offset + items.length : null,
        total: typeof total === "number" ? total : null,
      };
    },

    async countEntities(
      opts: Types.CountEntitiesOptions = {},
    ): Promise<number> {
      const o = options(opts, "countEntities", [
        "entityType",
        "prop",
        "includeAll",
      ]);
      const result = record(
        await transport.get(
          "/ontology/entities/page",
          scoped({
            entity_type: text(o.entityType, "entityType"),
            prop: strings(o.prop, "prop"),
            include_all: bool(o.includeAll, "includeAll"),
            include_total: true,
            view: "summary",
            limit: 1,
          }),
        ),
      );
      return typeof result.total === "number" ? result.total : 0;
    },

    async getEntities(
      entityIds: string[],
      opts: Types.GetEntitiesOptions = {},
    ): Promise<Types.EntityRecord[]> {
      return (await readEntities("getEntities", entityIds, opts)).items;
    },

    /**
     * Records for the readable ids plus one `refs` entry per requested id, so
     * no id is silently dropped: a merged-away id redirects to its survivor
     * (whose record is in `items`) and a deleted id carries its tombstone.
     */
    resolveEntities(
      entityIds: string[],
      opts: Types.GetEntitiesOptions = {},
    ): Promise<Types.ResolvedEntities> {
      return readEntities("resolveEntities", entityIds, opts);
    },

    /**
     * Find the entities that answer to source identifiers, following identity
     * resolution merges. A record that still names a merged-away entity by its
     * old id resolves to the entity that survived. Every value is returned in
     * order; an id nothing visible answers to is `unresolved`, and one that
     * names several live entities is `ambiguous` with all of them listed.
     */
    async resolveIdentifiers(
      namespace: string,
      values: (string | number)[],
      opts: Types.ResolveIdentifiersOptions = {},
    ): Promise<Types.IdentifierResolution> {
      const o = options(opts, "resolveIdentifiers", ["entityType"]);
      const name =
        text(namespace, "namespace") ?? invalid("namespace is required.");
      if (!Array.isArray(values) || values.length === 0)
        invalid("values must contain at least one identifier.");
      const submitted = values.map((value) => {
        if (typeof value === "number" && Number.isFinite(value))
          return String(value);
        if (typeof value === "string" && value) return value;
        return invalid(
          "Each identifier value must be a non-empty string or a number.",
        );
      });
      const result = record(
        await transport.post("/ontology/identifiers/resolve", scoped(), {
          namespace: name,
          values: submitted,
          entity_type: text(o.entityType, "entityType") ?? null,
        }, { read: true }),
      );
      const items = Array.isArray(result.items) ? result.items : [];
      return {
        namespace:
          typeof result.namespace === "string" ? result.namespace : name,
        entityType:
          typeof result.entity_type === "string" ? result.entity_type : null,
        items: items.map((raw) => {
          const item = record(raw);
          const matches = Array.isArray(item.matches) ? item.matches : [];
          return {
            value: String(item.value),
            normalizedValue:
              typeof item.normalized_value === "string"
                ? item.normalized_value
                : null,
            status: item.status as Types.IdentifierResolutionItem["status"],
            reason: (item.reason ??
              null) as Types.IdentifierResolutionItem["reason"],
            matches: matches.map((rawMatch) => {
              const match = record(rawMatch);
              return {
                entityId: String(match.entity_id),
                entityType: String(match.entity_type),
                canonicalName:
                  typeof match.canonical_name === "string"
                    ? match.canonical_name
                    : null,
                matchedVia:
                  match.matched_via as Types.IdentifierMatch["matchedVia"],
                mergedMemberIds: Array.isArray(match.merged_member_ids)
                  ? match.merged_member_ids.map(String)
                  : [],
              };
            }),
          };
        }),
      };
    },

    async traverseRelationships(
      startEntityIds: string[],
      opts: Types.TraverseRelationshipsOptions,
    ): Promise<Types.RelationshipTraversal> {
      const o = options(opts, "traverseRelationships", [
        "relationshipTypes",
        "direction",
        "maxDepth",
        "maxEdges",
        "entityTypes",
        "includeEntities",
        "view",
        "validAt",
        "validFrom",
        "validTo",
      ]);
      const relationshipTypes = strings(o.relationshipTypes, "relationshipTypes");
      if (relationshipTypes.length === 0)
        invalid("relationshipTypes must name at least one relationship type.");
      if (
        o.direction != null &&
        o.direction !== "out" &&
        o.direction !== "in" &&
        o.direction !== "both"
      )
        invalid("direction must be out, in or both.");
      const result = record(
        await transport.post("/ontology/relationships/traverse", scoped(), {
          start_entity_ids: uuidList(startEntityIds, "startEntityIds"),
          relationship_types: relationshipTypes,
          direction: o.direction,
          max_depth:
            o.maxDepth == null ? undefined : integer(o.maxDepth, "maxDepth", 1, 1),
          max_edges:
            o.maxEdges == null ? undefined : integer(o.maxEdges, "maxEdges", 1, 1),
          entity_types:
            o.entityTypes == null
              ? undefined
              : strings(o.entityTypes, "entityTypes"),
          include_entities: bool(o.includeEntities, "includeEntities"),
          view: view(o.view),
          valid_at: optionalIsoDate(o.validAt, "validAt"),
          valid_from: optionalIsoDate(o.validFrom, "validFrom"),
          valid_to: optionalIsoDate(o.validTo, "validTo"),
        }, { read: true }),
      );
      const entities = Array.isArray(result.entities) ? result.entities : [];
      return {
        startEntityIds: Array.isArray(result.start_entity_ids)
          ? result.start_entity_ids.map(String)
          : [],
        edges: Array.isArray(result.edges)
          ? (result.edges as Types.TraversedRelationship[])
          : [],
        entities: entities.map((raw) => {
          const entity = record(raw);
          return {
            id: String(entity.id),
            entityType:
              typeof entity.entity_type === "string" ? entity.entity_type : null,
            canonicalName:
              typeof entity.canonical_name === "string"
                ? entity.canonical_name
                : null,
            depth: typeof entity.depth === "number" ? entity.depth : 0,
          };
        }),
        depthReached:
          typeof result.depth_reached === "number" ? result.depth_reached : 0,
        truncated: result.truncated === true,
        truncatedReason:
          result.truncated_reason === "max_edges" ||
          result.truncated_reason === "max_depth"
            ? result.truncated_reason
            : null,
      };
    },

    /**
     * The document page and quote behind each of an entity's cited property
     * values, newest first within a property. A citation of a document the
     * reader may not open is left out and counted in `withheldCount`; in a
     * published app that is every document its publisher did not release as
     * evidence.
     */
    async getEntityDocumentCitations(
      entityId: string,
    ): Promise<Types.EntityDocumentCitations> {
      const id = uuid(entityId, "entityId");
      const result = record(
        await transport.get(
          `/ontology/entities/${encodeURIComponent(id)}/document-citations`,
          scoped(),
        ),
      );
      const properties = record(result.properties ?? {});
      return {
        properties: Object.fromEntries(
          Object.entries(properties).map(([name, citations]) => [
            name,
            (Array.isArray(citations) ? citations : []).map(documentCitation),
          ]),
        ),
        withheldCount:
          typeof result.withheld_count === "number" ? result.withheld_count : 0,
        complete: result.complete !== false,
      };
    },

    async searchEntities(
      opts: Types.SearchEntitiesOptions,
    ): Promise<Types.Page<Types.EntityRecord> & { total: number }> {
      const o = options(opts, "searchEntities", [
        "query",
        "entityTypes",
        "limit",
        "offset",
        "includeAll",
      ]);
      const query = text(o.query, "query");
      if (!query) invalid("searchEntities requires a query.");
      const limit = integer(o.limit, "limit", 50, 1);
      const offset = integer(o.offset, "offset", 0, 0);
      const result = record(
        await transport.get(
          "/network/search",
          scoped({
            q: query,
            entity_type: strings(o.entityTypes, "entityTypes"),
            limit,
            offset,
            include_all: bool(o.includeAll, "includeAll"),
          }),
        ),
      );
      return {
        items: (result.results as Types.EntityRecord[]) ?? [],
        total: typeof result.total === "number" ? result.total : 0,
        limit,
        offset,
        hasMore: result.has_more === true,
        nextOffset:
          typeof result.next_offset === "number" ? result.next_offset : null,
      };
    },
  };
}

function documentCitation(value: unknown): Types.DocumentCitation {
  const row = (value ?? {}) as Record<string, unknown>;
  return {
    documentId: String(row.document_id),
    documentTitle:
      typeof row.document_title === "string" ? row.document_title : null,
    pageNumber: typeof row.page_number === "number" ? row.page_number : null,
    chunkId: typeof row.chunk_id === "string" ? row.chunk_id : null,
    quote: String(row.quote ?? ""),
    verification:
      row.verification && typeof row.verification === "object"
        ? (row.verification as Record<string, unknown>)
        : null,
    recordedAt: String(row.recorded_at ?? ""),
    valueFingerprint:
      typeof row.value_fingerprint === "string" ? row.value_fingerprint : null,
  };
}
