'use strict';

const { fetchEntityPage } = require('../lib/records');
const { ENTITY_ID } = require('../lib/samples');

const PAGE_SIZE = 100;

// Zapier asks for dropdown pages by number; each is one offset page by name.
const perform = async (z, bundle) => {
  if (!bundle.inputData.project_id) {
    return [];
  }
  const pageNumber = (bundle.meta && bundle.meta.page) || 0;
  const page = await fetchEntityPage(z, {
    project_id: bundle.inputData.project_id,
    entity_type: bundle.inputData.entity_type,
    order_by: 'name:asc',
    view: 'summary',
    limit: PAGE_SIZE,
    offset: pageNumber ? pageNumber * PAGE_SIZE : undefined,
  });
  return page.items.map((row) => ({
    id: row.id,
    name: row.canonical_name || row.id,
    entity_type: row.entity_type,
  }));
};

module.exports = {
  key: 'recordList',
  noun: 'Record',
  display: {
    label: 'List Records',
    description: 'Lists records of a Lodge project by name.',
    hidden: true,
  },
  operation: {
    perform,
    canPaginate: true,
    sample: { id: ENTITY_ID, name: 'Badger Steel Supply', entity_type: 'customer' },
    outputFields: [
      { key: 'id', label: 'Entity Id' },
      { key: 'name', label: 'Name' },
      { key: 'entity_type', label: 'Record Type' },
    ],
  },
};
