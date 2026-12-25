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
const { baseOutputFields, toRecord } = require('../lib/records');
const { record } = require('../lib/samples');

// Lodge refuses a second record of the same type with the same name (ignoring
// case and spacing) with 409 and names the existing one in the error. The
// record type is read only when the step sets a property.
const perform = async (z, bundle) => {
  const { project_id: projectId, entity_type: typeName } = bundle.inputData;
  const type = setsProperties(bundle.inputData) ? await typeForInput(z, bundle) : null;
  const body = {
    project_id: projectId,
    entity_type: typeName,
    canonical_name: bundle.inputData.name,
    properties: buildProperties(z, bundle, type).properties,
  };
  if (bundle.inputData.summary) {
    body.context_summary = bundle.inputData.summary;
  }
  const response = await z.request({
    url: `${BASE_URL}/api/ontology/entities`,
    method: 'POST',
    body,
  });
  return { ...toRecord(response.data, projectId), created: response.data.created };
};

module.exports = {
  key: 'createRecord',
  noun: 'Record',
  display: {
    label: 'Create Record',
    description: 'Creates a record of a chosen type in a Lodge project.',
  },
  operation: {
    inputFields: [
      fields.project,
      fields.entityType({ required: true, writable: true }),
      {
        key: 'name',
        label: 'Name',
        required: true,
        helpText: 'The record name, such as the customer or part name.',
      },
      {
        key: 'summary',
        label: 'Summary',
        type: 'text',
        required: false,
        helpText: 'A short description of the record, up to 4,000 characters.',
      },
      propertyInputFields(true),
      fields.otherProperties,
      fields.effectiveDate,
    ],
    perform,
    sample: { ...record, created: true },
    outputFields: [
      ...baseOutputFields,
      { key: 'created', label: 'Created', type: 'boolean' },
      propertyOutputFields,
    ],
  },
};
