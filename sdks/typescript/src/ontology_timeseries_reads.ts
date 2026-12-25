import type * as Types from "./ontology_types.js";
import { decodeTransitions } from "./ontology_transitions.js";

type Invalid = (message: string) => never;
type Options = <T extends object>(
  value: T | undefined,
  method: string,
  allowed: readonly (keyof T & string)[],
) => T;

type TimeSeriesReadDependencies = {
  transport: Types.OntologyTransport;
  scoped: (query?: Types.Query) => Types.Query;
  entityPath: (entityId: string, suffix?: string) => string;
  record: (value: unknown) => Record<string, unknown>;
  invalid: Invalid;
  options: Options;
  uuid: (value: unknown, name: string) => string;
  uuidList: (value: unknown, name: string) => string[];
  text: (value: unknown, name: string) => string | undefined;
  strings: (value: unknown, name: string) => string[];
  integer: (value: unknown, name: string, fallback: number, minimum: number) => number;
  bool: (value: unknown, name: string) => boolean | undefined;
  isoDate: (value: unknown, name: string) => string;
  view: (value: unknown) => Types.EntityView | undefined;
  historySummaryRequest: typeof import("./ontology_summary.js").historySummaryRequest;
  summaryDecoder: typeof import("./ontology_summary.js").summaryDecoder;
  summaryRead: <T>(read: () => Promise<T>) => Promise<T>;
};

const GRANULARITIES = new Set<string>([
  "raw",
  "minute",
  "hour",
  "day",
  "month",
  "year",
]);

export function createOntologyTimeSeriesReads({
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
}: TimeSeriesReadDependencies) {
  return {
    listEntityTimeSeries(entityId: string): Promise<unknown[]> {
      return transport.get(
        entityPath(uuid(entityId, "entityId"), "/timeseries"),
        scoped(),
      ) as Promise<unknown[]>;
    },

    getEntityTimeSeries(
      entityId: string,
      propertyName: string,
      opts: Types.TimeSeriesOptions,
    ): Promise<unknown> {
      const o = options(opts, "getEntityTimeSeries", [
        "start",
        "end",
        "granularity",
        "limit",
      ]);
      const property = text(propertyName, "propertyName");
      if (!property) invalid("propertyName is required.");
      const validProperty = property as string;
      const granularity = o.granularity ?? "raw";
      if (typeof granularity !== "string" || !GRANULARITIES.has(granularity)) {
        invalid("granularity must be raw, minute, hour, day, month, or year.");
      }
      const validGranularity = granularity as Types.Granularity;
      return transport.get(
        entityPath(
          uuid(entityId, "entityId"),
          `/timeseries/${encodeURIComponent(validProperty)}`,
        ),
        scoped({
          start: isoDate(o.start, "start"),
          end: isoDate(o.end, "end"),
          granularity: validGranularity,
          limit: integer(o.limit, "limit", 10_000, 1),
        }),
      );
    },

    getEntityTimeSeriesSnapshot(
      entityId: string,
      opts: Types.SnapshotOptions,
    ): Promise<unknown> {
      const o = options(opts, "getEntityTimeSeriesSnapshot", ["asOf"]);
      return transport.get(
        `/network/entity/${encodeURIComponent(uuid(entityId, "entityId"))}/timeseries-snapshot`,
        scoped({
          as_of: isoDate(o.asOf, "asOf"),
        }),
      );
    },

    async getEntitiesTimeSeriesSnapshot(
      entityIds: string[],
      opts: Types.SnapshotBatchOptions,
    ): Promise<Types.EntitySnapshotBatch> {
      const o = options(opts, "getEntitiesTimeSeriesSnapshot", [
        "asOf",
        "propertyNames",
        "includeSnapshot",
        "includeHistory",
        "historySummary",
      ]);
      const propertyNames =
        o.propertyNames == null
          ? null
          : strings(o.propertyNames, "propertyNames");
      if (o.includeSnapshot === false && o.historySummary == null)
        invalid("includeSnapshot=false requires historySummary.");
      const body = {
        entity_ids: uuidList(entityIds, "entityIds"),
        as_of: isoDate(o.asOf, "asOf"),
        property_names: propertyNames,
        ...(o.includeSnapshot === undefined
          ? {}
          : { include_snapshot: bool(o.includeSnapshot, "includeSnapshot") }),
        ...(o.includeHistory === undefined
          ? {}
          : { include_history: bool(o.includeHistory, "includeHistory") }),
        ...(o.historySummary == null
          ? {}
          : {
              history_summary: historySummaryRequest(o.historySummary, invalid).body,
            }),
      };
      const path = "/ontology/entities/timeseries-snapshot/batch";
      // A summary read is retried by `summaryRead`, not also by the transport.
      const read = o.historySummary
        ? () => transport.post(path, scoped(), body, { ownRetry: true })
        : () => transport.post(path, scoped(), body, { read: true });
      const result = record(
        await (o.historySummary ? summaryRead(read) : read()),
      );
      const items = Array.isArray(result.items) ? result.items : [];
      const decodeSummaries = summaryDecoder(result, invalid);
      return {
        asOf: String(result.as_of ?? ""),
        ...(o.includeHistory
          ? { historiesComplete: result.histories_complete === true }
          : {}),
        ...(o.historySummary
          ? { summariesComplete: result.summaries_complete === true }
          : {}),
        items: items.map((raw) => {
          const item = record(raw);
          return {
            entityId: String(item.entity_id),
            values: (item.values as Types.SnapshotValue[]) ?? [],
            ...(o.includeHistory ? { histories: record(item.histories) } : {}),
            ...(o.historySummary
              ? {
                  summaries: decodeSummaries(item.summaries),
                }
              : {}),
          };
        }),
      };
    },

    async queryEntitiesTimeSeriesSummary(
      opts: Types.SummaryCohortOptions,
    ): Promise<Types.EntitySummaryCohort> {
      const o = options(opts, "queryEntitiesTimeSeriesSummary", [
        "entityType",
        "prop",
        "groupFilters",
        "fields",
        "view",
        "propertyNames",
        "historySummary",
        "limit",
        "cursor",
      ]);
      const entityType = text(o.entityType, "entityType");
      if (!entityType) invalid("entityType is required.");
      const propertyNames = strings(o.propertyNames, "propertyNames");
      if (!propertyNames.length) invalid("propertyNames is required.");
      const cohortView = view(o.view) ?? "full";
      const summary = historySummaryRequest(o.historySummary, invalid);
      const rawFilters = record(o.groupFilters);
      const groupFilters = Object.fromEntries(
        Object.entries(rawFilters).map(([name, values]) => [
          name,
          strings(values, `groupFilters.${name}`),
        ]),
      );
      const result = record(
        await summaryRead(() =>
          transport.post(
            "/ontology/entities/timeseries-snapshot/batch",
            scoped(),
            {
              entity_ids: [],
              cohort: {
                entity_type: entityType,
                prop: strings(o.prop, "prop"),
                group_filters: groupFilters,
                fields: strings(o.fields, "fields"),
                view: cohortView,
                limit: integer(o.limit, "limit", 1_000, 1),
                cursor: o.cursor == null ? null : uuid(o.cursor, "cursor"),
              },
              as_of: summary.end,
              include_snapshot: false,
              property_names: propertyNames,
              history_summary: summary.body,
            },
            { ownRetry: true },
          ),
        ),
      );
      const items = Array.isArray(result.items) ? result.items : [];
      const decodeSummaries = summaryDecoder(result, invalid);
      return {
        asOf: String(result.as_of ?? ""),
        summariesComplete: result.summaries_complete === true,
        hasMore: result.has_more === true,
        nextCursor:
          typeof result.next_cursor === "string" ? result.next_cursor : null,
        requestedLimit: Number(result.requested_limit ?? 0),
        effectiveLimit: Number(result.effective_limit ?? 0),
        ...(result.summary_index == null
          ? {}
          : { summaryIndex: result.summary_index as Types.SummaryProjectionIndex }),
        ...(result.summary_transitions == null
          ? {}
          : { summaryTransitions: decodeTransitions(result.summary_transitions) }),
        ...(result.summary_projection == null
          ? {}
          : {
              summaryProjection: result.summary_projection as Types.EntitySummaryCohort["summaryProjection"],
            }),
        items: items.map((raw) => {
          const item = record(raw);
          return {
            entityId: String(item.entity_id),
            entity: record(item.entity) as Types.EntityRecord,
            values: [],
            summaries: decodeSummaries(item.summaries),
          };
        }),
      };
    },

  };
}
