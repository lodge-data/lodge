import type { SchemaFormValue } from "@/api/types";

export interface RequestSlicingParam {
  config_key: string;
  query_name: string;
}

export interface RequestSlicingStreamFeature {
  key: string;
  title: string;
  table_name?: string | null;
  params: RequestSlicingParam[];
  required: string[];
  required_any: string[][];
  auto_discover: string[];
}

export interface RequestSlicingPartitionFieldFeature {
  config_key: string;
  list_key: string;
  title: string;
  discoverable: boolean;
  description?: string;
}

export interface RequestSlicingFeature {
  enabled: true;
  stream_field: string;
  default_streams: string[];
  partition_field: string;
  auto_partition_field?: string | null;
  max_requests_field?: string | null;
  max_records_field?: string | null;
  advanced_fields: string[];
  partition_fields: RequestSlicingPartitionFieldFeature[];
  streams: RequestSlicingStreamFeature[];
}

export interface RequestSlicingStreamSummary {
  key: string;
  title: string;
  tableName: string | null;
  configuredFields: string[];
  autoDiscoveredFields: string[];
  missingRequirements: string[];
  configuredRequestCount: number | null;
}

const REQUEST_SLICING_FEATURE_KEY = "request_slicing";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringArray(value: unknown): string[] | null {
  if (!Array.isArray(value) || value.some((item) => typeof item !== "string")) {
    return null;
  }
  return value;
}

function paramArray(value: unknown): RequestSlicingParam[] | null {
  if (!Array.isArray(value)) return null;
  const out: RequestSlicingParam[] = [];
  for (const item of value) {
    if (!isRecord(item)) return null;
    if (
      typeof item.config_key !== "string" ||
      typeof item.query_name !== "string"
    ) {
      return null;
    }
    out.push({ config_key: item.config_key, query_name: item.query_name });
  }
  return out;
}

function streamArray(value: unknown): RequestSlicingStreamFeature[] | null {
  if (!Array.isArray(value)) return null;
  const out: RequestSlicingStreamFeature[] = [];
  for (const item of value) {
    if (!isRecord(item)) return null;
    const params = paramArray(item.params);
    const required = stringArray(item.required);
    const autoDiscover = stringArray(item.auto_discover) ?? [];
    const rawRequiredAny = Array.isArray(item.required_any)
      ? item.required_any
      : null;
    if (
      typeof item.key !== "string" ||
      typeof item.title !== "string" ||
      !params ||
      !required ||
      !rawRequiredAny
    ) {
      return null;
    }
    const requiredAny: string[][] = [];
    for (const group of rawRequiredAny) {
      const parsed = stringArray(group);
      if (!parsed) return null;
      requiredAny.push(parsed);
    }
    out.push({
      key: item.key,
      title: item.title,
      table_name: typeof item.table_name === "string" ? item.table_name : null,
      params,
      required,
      required_any: requiredAny,
      auto_discover: autoDiscover,
    });
  }
  return out;
}

function partitionFieldArray(
  value: unknown,
): RequestSlicingPartitionFieldFeature[] | null {
  if (!Array.isArray(value)) return null;
  const out: RequestSlicingPartitionFieldFeature[] = [];
  for (const item of value) {
    if (!isRecord(item)) return null;
    if (
      typeof item.config_key !== "string" ||
      typeof item.list_key !== "string" ||
      typeof item.title !== "string"
    ) {
      return null;
    }
    out.push({
      config_key: item.config_key,
      list_key: item.list_key,
      title: item.title,
      discoverable: item.discoverable === true,
      description:
        typeof item.description === "string" ? item.description : undefined,
    });
  }
  return out;
}

export function parseRequestSlicingFeature(
  features: Record<string, unknown> | null | undefined,
): RequestSlicingFeature | null {
  const raw = features?.[REQUEST_SLICING_FEATURE_KEY];
  if (!isRecord(raw) || raw.enabled !== true) return null;

  const defaultStreams = stringArray(raw.default_streams);
  const advancedFields = stringArray(raw.advanced_fields);
  const streams = streamArray(raw.streams);
  const partitionFields = partitionFieldArray(raw.partition_fields);
  if (
    typeof raw.stream_field !== "string" ||
    typeof raw.partition_field !== "string" ||
    !defaultStreams ||
    !advancedFields ||
    !streams ||
    !partitionFields
  ) {
    return null;
  }

  return {
    enabled: true,
    stream_field: raw.stream_field,
    default_streams: defaultStreams,
    partition_field: raw.partition_field,
    auto_partition_field:
      typeof raw.auto_partition_field === "string"
        ? raw.auto_partition_field
        : null,
    max_requests_field:
      typeof raw.max_requests_field === "string"
        ? raw.max_requests_field
        : null,
    max_records_field:
      typeof raw.max_records_field === "string" ? raw.max_records_field : null,
    advanced_fields: advancedFields,
    partition_fields: partitionFields,
    streams,
  };
}

export function selectedRequestSlicingStreams(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
): string[] {
  const configured = config[feature.stream_field];
  if (
    Array.isArray(configured) &&
    configured.every((item) => typeof item === "string") &&
    configured.length > 0
  ) {
    return configured;
  }
  return feature.default_streams;
}

export function requestSlicingAdvancedFields(
  feature: RequestSlicingFeature,
): Set<string> {
  return new Set(
    [
      feature.partition_field,
      feature.auto_partition_field,
      feature.max_requests_field,
      feature.max_records_field,
      ...feature.advanced_fields,
    ].filter((field): field is string => Boolean(field)),
  );
}

export function requestSlicingFieldTitle(
  feature: RequestSlicingFeature,
  configKey: string,
): string {
  const partitionField = feature.partition_fields.find(
    (field) => field.config_key === configKey,
  );
  if (partitionField) return partitionField.title;
  return configKey.replace(/_/g, " ");
}

function hasMeaningfulValue(value: unknown): boolean {
  if (value === undefined || value === null) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "object") return Object.keys(value).length > 0;
  return true;
}

function partitionValues(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
  configKey: string,
): unknown[] {
  const partitionField = feature.partition_fields.find(
    (field) => field.config_key === configKey,
  );
  if (!partitionField) return [];
  const group = config[feature.partition_field];
  if (!isRecord(group)) return [];
  const raw = group[partitionField.list_key];
  return Array.isArray(raw) ? raw.filter(hasMeaningfulValue) : [];
}

function hasConfiguredField(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
  configKey: string,
): boolean {
  return (
    hasMeaningfulValue(config[configKey]) ||
    partitionValues(config, feature, configKey).length > 0
  );
}

function canAutoDiscover(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
  configKey: string,
  stream?: RequestSlicingStreamFeature,
): boolean {
  const autoField = feature.auto_partition_field;
  const autoEnabled =
    autoField === null ||
    autoField === undefined ||
    config[autoField] === undefined ||
    config[autoField] === true;
  if (!autoEnabled) return false;
  if (stream?.auto_discover.includes(configKey)) return true;
  return feature.partition_fields.some(
    (field) => field.config_key === configKey && field.discoverable,
  );
}

function configuredValueCount(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
  configKey: string,
): number {
  const listCount = partitionValues(config, feature, configKey).length;
  if (listCount > 0) return listCount;
  return hasMeaningfulValue(config[configKey]) ? 1 : 0;
}

function configuredRequestCount(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
  stream: RequestSlicingStreamFeature,
): number | null {
  const requiredUsesDiscovery = stream.required.some(
    (field) =>
      !hasConfiguredField(config, feature, field) &&
      canAutoDiscover(config, feature, field, stream),
  );
  const requiredAnyUsesDiscovery = stream.required_any.some(
    (group) =>
      !group.some((field) => hasConfiguredField(config, feature, field)) &&
      group.some((field) => canAutoDiscover(config, feature, field, stream)),
  );
  if (requiredUsesDiscovery || requiredAnyUsesDiscovery) return null;

  let total = 1;
  for (const param of stream.params) {
    const count = configuredValueCount(config, feature, param.config_key);
    if (count === 0) continue;
    total *= count;
  }
  return total;
}

export function requestSlicingSummaries(
  config: SchemaFormValue,
  feature: RequestSlicingFeature,
): RequestSlicingStreamSummary[] {
  const streamMap = new Map(
    feature.streams.map((stream) => [stream.key, stream]),
  );
  return selectedRequestSlicingStreams(config, feature)
    .map((key) => streamMap.get(key))
    .filter((stream): stream is RequestSlicingStreamFeature => Boolean(stream))
    .map((stream) => {
      const configuredFields = new Set<string>();
      const autoDiscoveredFields = new Set<string>();
      const missingRequirements: string[] = [];

      for (const requiredField of stream.required) {
        if (hasConfiguredField(config, feature, requiredField)) {
          configuredFields.add(requiredField);
        } else if (canAutoDiscover(config, feature, requiredField, stream)) {
          autoDiscoveredFields.add(requiredField);
        } else {
          missingRequirements.push(
            requestSlicingFieldTitle(feature, requiredField),
          );
        }
      }

      for (const group of stream.required_any) {
        const configured = group.find((field) =>
          hasConfiguredField(config, feature, field),
        );
        if (configured) {
          configuredFields.add(configured);
          continue;
        }
        const discoverable = group.find((field) =>
          canAutoDiscover(config, feature, field, stream),
        );
        if (discoverable) {
          autoDiscoveredFields.add(discoverable);
          continue;
        }
        missingRequirements.push(
          group
            .map((field) => requestSlicingFieldTitle(feature, field))
            .join(" or "),
        );
      }

      return {
        key: stream.key,
        title: stream.title,
        tableName: stream.table_name ?? null,
        configuredFields: Array.from(configuredFields),
        autoDiscoveredFields: Array.from(autoDiscoveredFields),
        missingRequirements,
        configuredRequestCount: configuredRequestCount(config, feature, stream),
      };
    });
}
