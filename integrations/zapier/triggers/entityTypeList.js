'use strict';

const { fetchEntityTypes } = require('../lib/ontology');

const toChoice = (type) => ({ id: type.name, name: type.display_name || type.name });

const perform = (writable) => async (z, bundle) => {
  if (!bundle.inputData.project_id) {
    return [];
  }
  const types = await fetchEntityTypes(z, bundle.inputData.project_id);
  // Records are created only under types in the project's type registry;
  // legacy project-local types are readable but not writable.
  return types.filter((type) => !writable || type.source === 'project').map(toChoice);
};

const definition = ({ key, label, description, writable }) => ({
  key,
  noun: 'Record Type',
  display: { label, description, hidden: true },
  operation: {
    perform: perform(writable),
    sample: { id: 'customer', name: 'Customer' },
    outputFields: [
      { key: 'id', label: 'Type Key' },
      { key: 'name', label: 'Type Name' },
    ],
  },
});

module.exports = {
  entityTypeList: definition({
    key: 'entityTypeList',
    label: 'List Record Types',
    description: 'Lists the active record types of a Lodge project.',
    writable: false,
  }),
  writableEntityTypeList: definition({
    key: 'writableEntityTypeList',
    label: 'List Writable Record Types',
    description: 'Lists the record types of a Lodge project that records can be created under.',
    writable: true,
  }),
};
