'use strict';

const fields = require('../lib/fields');
const { BASE_URL } = require('../lib/http');
const {
  buildProperties,
  propertyInputFields,
  propertyOutputFields,
  setsProperties,
  typeForInput,
} = require('../lib/ontology');
const { baseOutputFields, flattenProperties } = require('../lib/records');
const { record } = require('../lib/samples');

// Blank means the default, Yes.
const replacesValues = (value) =>
  value === undefined || value === null || value === '' || value === true || value === 'true' || value === 'yes';

// The record fields a profile update returns, besides its summary.
const UPDATE_OUTPUT_KEYS = ['id', 'entity_id', 'project_id', 'entity_type', 'name'];

const perform = async (z, bundle) => {
  const { project_id: projectId, entity_type: typeName, entity_id: entityId } = bundle.inputData;
  // The record type is read only when the step sets a property.
  const type = setsProperties(bundle.inputData) ? await typeForInput(z, bundle) : null;
  const { properties, dated } = buildProperties(z, bundle, type);
  const body = {};
  if (bundle.inputData.name) {
    body.display_name = bundle.inputData.name;
  }
  if (bundle.inputData.summary) {
    body.summary = bundle.inputData.summary;
  }
  if (Array.isArray(bundle.inputData.aliases) && bundle.inputData.aliases.length) {
    body.aliases = bundle.inputData.aliases;
  }
  if (Object.keys(properties).length) {
    body.properties = properties;
    // A flat value that replaces a different one is a correction in Lodge;
    // dated values add history instead and need no correction.
    const corrects = Object.keys(properties).filter((name) => !dated.includes(name));
    if (replacesValues(bundle.inputData.replace_values) && corrects.length) {
      body.corrects = corrects;
    }
  }
  if (!Object.keys(body).length) {
    throw new z.errors.Error(
      'Set at least one of Name, Summary, Aliases or a property to update.',
      'nothing_to_update',
      400,
    );
  }
  const response = await z.request({
    url: `${BASE_URL}/api/ontology/entities/${encodeURIComponent(entityId)}/profile`,
    method: 'PATCH',
    body,
  });
  const profile = response.data;
  return {
    id: profile.entity_id,
    entity_id: profile.entity_id,
    project_id: projectId,
    entity_type: typeName,
    name: profile.display_name,
    summary: profile.summary || '',
    properties: profile.properties || {},
    ...flattenProperties(profile.properties),
  };
};

module.exports = {
  key: 'updateRecord',
  noun: 'Record',
  display: {
    label: 'Update Record',
    description: 'Changes the name, summary, aliases or properties of a Lodge record.',
  },
  operation: {
    inputFields: [
      fields.project,
      fields.entityType({ required: true, writable: false }),
      fields.record,
      {
        key: 'name',
        label: 'Name',
        required: false,
        helpText: 'A new display name. Leave blank to keep the current one.',
      },
      {
        key: 'summary',
        label: 'Summary',
        type: 'text',
        required: false,
        helpText: 'A new summary, up to 4,000 characters. Leave blank to keep the current one.',
      },
      {
        key: 'aliases',
        label: 'Aliases',
        list: true,
        required: false,
        helpText: 'Other names for the record. When set, these replace the current aliases.',
      },
      propertyInputFields(false),
      fields.otherProperties,
      fields.effectiveDate,
      {
        key: 'replace_values',
        label: 'Replace Existing Values',
        type: 'boolean',
        default: 'true',
        required: false,
        helpText:
          'Yes replaces a different value the record already holds and records the new one as a correction. No refuses the update when a property already holds a different value. Properties Lodge keeps the history of are always added as new dated values.',
      },
    ],
    perform,
    sample: {
      id: record.entity_id,
      entity_id: record.entity_id,
      project_id: record.project_id,
      entity_type: record.entity_type,
      name: record.name,
      summary: record.context_summary,
      properties: record.properties,
      ...flattenProperties(record.properties),
    },
    outputFields: [
      ...baseOutputFields.filter((field) => UPDATE_OUTPUT_KEYS.includes(field.key)),
      { key: 'summary', label: 'Summary' },
      propertyOutputFields,
    ],
  },
};
