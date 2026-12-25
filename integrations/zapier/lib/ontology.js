'use strict';

const { BASE_URL } = require('./http');

const PROPERTY_PREFIX = 'property_';

const fetchEntityTypes = async (z, projectId) => {
  const response = await z.request({
    url: `${BASE_URL}/api/projects/${encodeURIComponent(projectId)}/ontology/effective`,
  });
  return (response.data.entity_types || []).filter((type) => !type.deprecated);
};

const findEntityType = async (z, projectId, typeName) => {
  const types = await fetchEntityTypes(z, projectId);
  return types.find((type) => type.name === typeName) || null;
};

// The properties a record type declares, skipping malformed entries.
const declaredProperties = (type) =>
  ((type && type.properties) || []).filter(
    (property) => property && typeof property.name === 'string',
  );

// The record type the step's Project and Record Type inputs name, or null.
const typeForInput = async (z, bundle) => {
  const { project_id: projectId, entity_type: typeName } = bundle.inputData;
  if (!projectId || !typeName) {
    return null;
  }
  return findEntityType(z, projectId, typeName);
};

const isBlank = (value) => value === undefined || value === null || value === '';

// Whether the step sets any property, so its record type must be read.
const setsProperties = (inputData) =>
  Object.entries(inputData).some(([key, value]) => key.startsWith(PROPERTY_PREFIX) && !isBlank(value)) ||
  Object.values(inputData.other_properties || {}).some((value) => !isBlank(value));

const labelFor = (property) =>
  property.name
    .split('_')
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');

const FIELD_TYPES = {
  string: 'string',
  url: 'string',
  enum: 'string',
  number: 'number',
  boolean: 'boolean',
  date: 'datetime',
  geometry: 'text',
  json: 'text',
};

const helpFor = (property) => {
  const parts = [];
  if (property.description) {
    parts.push(property.description);
  }
  if (property.type === 'json') {
    parts.push('Enter a JSON value, for example {"bin": "A-14"}.');
  }
  if (property.type === 'geometry') {
    parts.push('Enter WKT or GeoJSON, for example POINT (-89.4 43.07).');
  }
  if (property.temporal) {
    parts.push('Lodge keeps the history of this value. Set Effective Date when you fill it in.');
  }
  return parts.join(' ') || undefined;
};

const propertyInputField = (property, { requireDeclared }) => {
  const field = {
    key: `${PROPERTY_PREFIX}${property.name}`,
    label: labelFor(property),
    type: FIELD_TYPES[property.type] || 'string',
    required: Boolean(requireDeclared && property.required),
  };
  if (property.type === 'number' && property.integer) {
    field.type = 'integer';
  }
  if (property.type === 'enum' && Array.isArray(property.enum_values)) {
    field.choices = property.enum_values.map((value) => ({
      value: String(value),
      sample: String(value),
      label: String(value),
    }));
  }
  const helpText = helpFor(property);
  if (helpText) {
    field.helpText = helpText;
  }
  return field;
};

const propertyInputFields = (requireDeclared) => async (z, bundle) =>
  declaredProperties(await typeForInput(z, bundle)).map((property) =>
    propertyInputField(property, { requireDeclared }),
  );

const propertyOutputFields = async (z, bundle) =>
  declaredProperties(await typeForInput(z, bundle)).map((property) => ({
    key: `${PROPERTY_PREFIX}${property.name}`,
    label: labelFor(property),
  }));

const parseValue = (z, property, value) => {
  if (property && property.type === 'json' && typeof value === 'string') {
    try {
      return JSON.parse(value);
    } catch (error) {
      throw new z.errors.Error(
        `${labelFor(property)} must be valid JSON.`,
        'invalid_json_property',
        400,
      );
    }
  }
  return value;
};

// Collects the property values a create or update sends: the per-property
// fields, then the free-form Other Properties, refusing a name given twice.
// A property the type keeps history for is sent dated, starting at the
// Effective Date, which Lodge requires for such a property. Returns the
// values and the names sent dated.
const buildProperties = (z, bundle, type) => {
  const declared = new Map(declaredProperties(type).map((property) => [property.name, property]));
  const values = {};
  for (const [key, value] of Object.entries(bundle.inputData)) {
    if (key.startsWith(PROPERTY_PREFIX) && !isBlank(value)) {
      values[key.slice(PROPERTY_PREFIX.length)] = value;
    }
  }
  for (const [name, value] of Object.entries(bundle.inputData.other_properties || {})) {
    const key = name.trim();
    if (!key || isBlank(value)) {
      continue;
    }
    if (Object.prototype.hasOwnProperty.call(values, key)) {
      throw new z.errors.Error(
        `${key} is set both in its own field and in Other Properties. Set it in one place.`,
        'duplicate_property',
        400,
      );
    }
    values[key] = value;
  }
  const effectiveDate = bundle.inputData.effective_date;
  const properties = {};
  const dated = [];
  for (const [name, raw] of Object.entries(values)) {
    const property = declared.get(name);
    const value = parseValue(z, property, raw);
    if (property && property.temporal) {
      if (isBlank(effectiveDate)) {
        throw new z.errors.Error(
          `Lodge keeps the history of ${labelFor(property)}. Set Effective Date to when this value took effect.`,
          'effective_date_required',
          400,
        );
      }
      properties[name] = { value, valid_from: effectiveDate };
      dated.push(name);
    } else {
      properties[name] = value;
    }
  }
  return { properties, dated };
};

module.exports = {
  PROPERTY_PREFIX,
  buildProperties,
  declaredProperties,
  fetchEntityTypes,
  propertyInputFields,
  propertyOutputFields,
  setsProperties,
  typeForInput,
};
