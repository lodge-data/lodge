'use strict';

const { BASE_URL } = require('./http');
const { PROPERTY_PREFIX } = require('./ontology');

const PAGE_URL = `${BASE_URL}/api/ontology/entities/page`;

// One page of entities. `prop` repeats, so the query string is built here
// rather than through `params`, which would join the values.
const fetchEntityPage = async (z, query) => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (Array.isArray(value)) {
      value.forEach((item) => search.append(key, item));
    } else if (value !== undefined && value !== null && value !== '') {
      search.append(key, String(value));
    }
  }
  const response = await z.request({ url: `${PAGE_URL}?${search.toString()}` });
  return response.data;
};

const flatValue = (value) =>
  value !== null && typeof value === 'object' ? JSON.stringify(value) : value;

// Each property again as a top-level `property_<name>` field, so Zapier users
// can map it directly. Object and list values become JSON strings.
const flattenProperties = (properties) => {
  const flat = {};
  for (const [name, value] of Object.entries(properties || {})) {
    flat[`${PROPERTY_PREFIX}${name}`] = flatValue(value);
  }
  return flat;
};

// The fields every record output carries, before its properties.
const baseOutputFields = [
  { key: 'id', label: 'Id' },
  { key: 'entity_id', label: 'Entity Id' },
  { key: 'project_id', label: 'Project Id' },
  { key: 'entity_type', label: 'Record Type' },
  { key: 'name', label: 'Name' },
  { key: 'aliases[]', label: 'Aliases' },
  { key: 'context_summary', label: 'Summary' },
  { key: 'mention_count', label: 'Mention Count', type: 'integer' },
  { key: 'created_at', label: 'Created At', type: 'datetime' },
  { key: 'updated_at', label: 'Updated At', type: 'datetime' },
];

// A Lodge entity as Zapier users map it: identity, the nested `properties`
// object, and each property again as a top-level `property_<name>` field.
const toRecord = (row, projectId) => {
  const properties = row.properties || {};
  return {
    id: row.id,
    entity_id: row.id,
    project_id: projectId,
    entity_type: row.entity_type,
    name: row.canonical_name,
    aliases: row.aliases || [],
    context_summary: row.context_summary || '',
    mention_count: row.mention_count,
    created_at: row.created_at,
    updated_at: row.updated_at,
    properties,
    ...flattenProperties(properties),
  };
};

const normalizeName = (name) => String(name).split(/\s+/).filter(Boolean).join(' ').toLowerCase();

module.exports = {
  baseOutputFields,
  flattenProperties,
  fetchEntityPage,
  normalizeName,
  toRecord,
};
