'use strict';

const { propertyOutputFields } = require('../lib/ontology');
const { baseOutputFields, toRecord } = require('../lib/records');
const { record } = require('../lib/samples');
const polling = require('../lib/polling');

const perform = async (z, bundle) => {
  const page = await polling.fetchRecent(z, bundle, 'created_at:desc');
  return page.items.map((row) => toRecord(row, bundle.inputData.project_id));
};

module.exports = {
  key: 'newRecord',
  noun: 'Record',
  display: {
    label: 'New Record',
    description: 'Triggers when a record is added to a Lodge project.',
  },
  operation: {
    type: 'polling',
    inputFields: polling.inputFields,
    perform,
    sample: record,
    outputFields: [...baseOutputFields, propertyOutputFields],
  },
};
