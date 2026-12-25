'use strict';

const { propertyOutputFields } = require('../lib/ontology');
const { baseOutputFields, toRecord } = require('../lib/records');
const { record } = require('../lib/samples');
const polling = require('../lib/polling');

// Each change is its own trigger event: the id pairs the record with the time
// it last changed, so every edit triggers once, including an edit that puts
// back an earlier value, while a record seen again unchanged does not.
const perform = async (z, bundle) => {
  const page = await polling.fetchRecent(z, bundle, 'updated_at:desc');
  return page.items.map((row) => ({
    ...toRecord(row, bundle.inputData.project_id),
    id: `${row.id}:${row.updated_at}`,
  }));
};

module.exports = {
  key: 'updatedRecord',
  noun: 'Record',
  display: {
    label: 'Updated Record',
    description: 'Triggers when a record in a Lodge project is added or changed.',
  },
  operation: {
    type: 'polling',
    inputFields: polling.inputFields,
    perform,
    sample: {
      ...record,
      id: `${record.entity_id}:${record.updated_at}`,
    },
    outputFields: [...baseOutputFields, propertyOutputFields],
  },
};
