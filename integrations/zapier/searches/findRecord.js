'use strict';

const fields = require('../lib/fields');
const { declaredProperties, propertyOutputFields, typeForInput } = require('../lib/ontology');
const { baseOutputFields, fetchEntityPage, normalizeName, toRecord } = require('../lib/records');
const { record } = require('../lib/samples');

const PAGE_LIMIT = 200;
const MAX_PAGES = 5;

const propertyChoices = async (z, bundle) => {
  const names = declaredProperties(await typeForInput(z, bundle)).map((property) => property.name);
  if (!names.length) {
    return [];
  }
  return [
    {
      key: 'property_name',
      label: 'Property',
      required: false,
      choices: names.map((name) => ({ value: name, sample: name, label: name })),
      helpText: 'Find records whose value for this property equals Property Value.',
    },
  ];
};

// Lodge's name search matches any part of a name. A record counts as found
// only when its name equals the searched name ignoring case and spacing,
// which is how Lodge decides that a new record would duplicate it.
const perform = async (z, bundle) => {
  const name = (bundle.inputData.name || '').trim();
  const propertyName = (bundle.inputData.property_name || '').trim();
  const propertyValue = bundle.inputData.property_value;
  const hasProperty = propertyName !== '' && propertyValue !== undefined && propertyValue !== '';
  if (!name && !hasProperty) {
    throw new z.errors.Error(
      'Enter a Name, or a Property and Property Value, to search by.',
      'search_criteria_required',
      400,
    );
  }
  if (propertyName && !hasProperty) {
    throw new z.errors.Error('Enter the Property Value to search for.', 'property_value_required', 400);
  }
  const query = {
    project_id: bundle.inputData.project_id,
    entity_type: bundle.inputData.entity_type,
    order_by: 'name:asc',
    view: 'full',
    limit: PAGE_LIMIT,
    search: name || undefined,
    prop: hasProperty
      ? [`${encodeURIComponent(propertyName)}:eq:${encodeURIComponent(String(propertyValue))}`]
      : [],
  };
  const wanted = name ? normalizeName(name) : null;
  const matches = [];
  let cursor;
  for (let pageNumber = 0; pageNumber < MAX_PAGES; pageNumber += 1) {
    const page = await fetchEntityPage(z, { ...query, cursor });
    for (const row of page.items) {
      if (wanted === null || normalizeName(row.canonical_name || '') === wanted) {
        matches.push(toRecord(row, bundle.inputData.project_id));
      }
    }
    if (!page.has_more || !page.next_cursor) {
      return matches;
    }
    cursor = page.next_cursor;
  }
  if (matches.length) {
    return matches;
  }
  throw new z.errors.Error(
    `More than ${PAGE_LIMIT * MAX_PAGES} records contain this name, so Lodge could not confirm whether one matches it exactly. Add a Property and Property Value to narrow the search.`,
    'search_too_broad',
    400,
  );
};

module.exports = {
  key: 'findRecord',
  noun: 'Record',
  display: {
    label: 'Find Record',
    description: 'Finds a record in a Lodge project by its exact name or by a property value.',
  },
  operation: {
    inputFields: [
      fields.project,
      fields.entityType({ required: true, writable: false }),
      {
        key: 'name',
        label: 'Name',
        required: false,
        helpText: 'The exact record name. Case and extra spaces are ignored.',
      },
      propertyChoices,
      {
        key: 'property_value',
        label: 'Property Value',
        required: false,
        helpText: 'The value the chosen Property must equal.',
      },
    ],
    perform,
    sample: record,
    outputFields: [...baseOutputFields, propertyOutputFields],
  },
};
