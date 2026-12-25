'use strict';

const { App, PROJECT_ID, appTester, bundle, lodge, mockOntology, page, row } = require('./helpers');

const find = App.searches.findRecord.operation;
const EXACT = '55555555-5555-4555-8555-555555555555';
const OTHER = '66666666-6666-4666-8666-666666666666';

const query = (extra) => ({
  project_id: PROJECT_ID,
  entity_type: 'customer',
  order_by: 'name:asc',
  view: 'full',
  limit: '200',
  ...extra,
});

describe('Find Record', () => {
  it('returns only records whose name matches ignoring case and spacing', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query(query({ search: 'Acme  Castings' }))
      .reply(
        200,
        page([row(OTHER, 'Acme Castings West'), row(EXACT, 'acme castings', { region: 'South' })]),
      );

    const result = await appTester(
      find.perform,
      bundle({ project_id: PROJECT_ID, entity_type: 'customer', name: ' Acme  Castings ' }),
    );

    expect(result.map((record) => record.entity_id)).toEqual([EXACT]);
    expect(result[0]).toMatchObject({ name: 'acme castings', property_region: 'South' });
  });

  it('filters by a property value', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query(query({ prop: 'account_number:eq:C%3A10%2F482' }))
      .reply(200, page([row(EXACT, 'Acme Castings', { account_number: 'C:10/482' })]));

    const result = await appTester(
      find.perform,
      bundle({
        project_id: PROJECT_ID,
        entity_type: 'customer',
        property_name: 'account_number',
        property_value: 'C:10/482',
      }),
    );

    expect(result.map((record) => record.entity_id)).toEqual([EXACT]);
  });

  it('follows the cursor until it finds the exact name', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query(query({ search: 'Acme' }))
      .reply(200, page([row(OTHER, 'Acme Bolt')], { has_more: true, next_cursor: 'c1' }));
    lodge()
      .get('/api/ontology/entities/page')
      .query(query({ search: 'Acme', cursor: 'c1' }))
      .reply(200, page([row(EXACT, 'ACME')]));

    const result = await appTester(
      find.perform,
      bundle({ project_id: PROJECT_ID, entity_type: 'customer', name: 'Acme' }),
    );

    expect(result.map((record) => record.entity_id)).toEqual([EXACT]);
  });

  it('refuses to report no match when the name search is too broad to confirm one', async () => {
    for (let index = 0; index < 5; index += 1) {
      lodge()
        .get('/api/ontology/entities/page')
        .query(query(index ? { search: 'Steel', cursor: `c${index}` } : { search: 'Steel' }))
        .reply(200, page([row(OTHER, 'Steel Partners')], { has_more: true, next_cursor: `c${index + 1}` }));
    }

    await expect(
      appTester(find.perform, bundle({ project_id: PROJECT_ID, entity_type: 'customer', name: 'Steel' })),
    ).rejects.toThrow('could not confirm whether one matches it exactly');
  });

  it('needs a name or a property value', async () => {
    await expect(
      appTester(find.perform, bundle({ project_id: PROJECT_ID, entity_type: 'customer' })),
    ).rejects.toThrow('Enter a Name, or a Property and Property Value, to search by.');
  });

  it('lists the type properties to search by', async () => {
    mockOntology();
    const dynamic = find.inputFields.find((field) => typeof field === 'function');

    const [field] = await appTester(dynamic, bundle({ project_id: PROJECT_ID, entity_type: 'customer' }));

    expect(field.key).toBe('property_name');
    expect(field.choices.map((choice) => choice.value)).toEqual([
      'account_number',
      'credit_limit',
      'tier',
      'status',
      'shipping_rules',
    ]);
  });

  it('pairs with Create Record as Find or Create', () => {
    expect(App.searchOrCreates.findRecord).toMatchObject({
      search: 'findRecord',
      create: 'createRecord',
    });
  });
});
