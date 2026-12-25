'use strict';

const {
  App,
  PROJECT_ID,
  appTester,
  bundle,
  customerType,
  lodge,
  mockOntology,
  page,
  row,
} = require('./helpers');

const FIRST = '11111111-1111-4111-8111-111111111111';
const SECOND = '22222222-2222-4222-8222-222222222222';

const pageQuery = (orderBy, extra = {}) => ({
  project_id: PROJECT_ID,
  order_by: orderBy,
  view: 'full',
  limit: '100',
  ...extra,
});

describe('dropdown triggers', () => {
  it('lists the projects the connection reaches', async () => {
    lodge()
      .get('/api/auth/me/projects')
      .reply(200, [{ id: PROJECT_ID, name: 'Distribution Operations' }]);

    const result = await appTester(App.triggers.projectList.operation.perform, bundle());

    expect(result).toEqual([{ id: PROJECT_ID, name: 'Distribution Operations' }]);
  });

  it('lists active record types and leaves out deprecated ones', async () => {
    mockOntology([
      customerType,
      { ...customerType, name: 'legacy_vendor', display_name: 'Legacy Vendor', deprecated: true },
      { ...customerType, name: 'note', display_name: 'Note', source: 'local', library_id: null },
    ]);

    const result = await appTester(
      App.triggers.entityTypeList.operation.perform,
      bundle({ project_id: PROJECT_ID }),
    );

    expect(result).toEqual([
      { id: 'customer', name: 'Customer' },
      { id: 'note', name: 'Note' },
    ]);
  });

  it('offers only registry types for creating records', async () => {
    mockOntology([
      customerType,
      { ...customerType, name: 'note', display_name: 'Note', source: 'local', library_id: null },
    ]);

    const result = await appTester(
      App.triggers.writableEntityTypeList.operation.perform,
      bundle({ project_id: PROJECT_ID }),
    );

    expect(result).toEqual([{ id: 'customer', name: 'Customer' }]);
  });

  it('pages the record dropdown by name', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query({
        project_id: PROJECT_ID,
        entity_type: 'customer',
        order_by: 'name:asc',
        view: 'summary',
        limit: '100',
        offset: '200',
      })
      .reply(200, page([{ id: FIRST, entity_type: 'customer', canonical_name: 'Acme', mention_count: 1 }]));

    const result = await appTester(
      App.triggers.recordList.operation.perform,
      bundle({ project_id: PROJECT_ID, entity_type: 'customer' }, { page: 2 }),
    );

    expect(result).toEqual([{ id: FIRST, name: 'Acme', entity_type: 'customer' }]);
  });
});

describe('New Record', () => {
  it('polls newest first and flattens properties', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query(pageQuery('created_at:desc', { entity_type: 'customer' }))
      .reply(
        200,
        page([
          row(SECOND, 'Lakeshore Fabrication', { region: 'North', shipping_rules: { dock: 4 } }),
          row(FIRST, 'Acme Castings', { region: 'South' }),
        ]),
      );

    const result = await appTester(
      App.triggers.newRecord.operation.perform,
      bundle({ project_id: PROJECT_ID, entity_type: 'customer' }),
    );

    expect(result.map((record) => record.id)).toEqual([SECOND, FIRST]);
    expect(result[0]).toMatchObject({
      id: SECOND,
      entity_id: SECOND,
      project_id: PROJECT_ID,
      entity_type: 'customer',
      name: 'Lakeshore Fabrication',
      properties: { region: 'North', shipping_rules: { dock: 4 } },
      property_region: 'North',
      property_shipping_rules: '{"dock":4}',
    });
  });

  it('polls every record type when none is chosen', async () => {
    lodge()
      .get('/api/ontology/entities/page')
      .query(pageQuery('created_at:desc'))
      .reply(200, page([]));

    const result = await appTester(
      App.triggers.newRecord.operation.perform,
      bundle({ project_id: PROJECT_ID }),
    );

    expect(result).toEqual([]);
  });

  it('describes the type properties as output fields', async () => {
    mockOntology();
    const dynamic = App.triggers.newRecord.operation.outputFields.find(
      (field) => typeof field === 'function',
    );

    const result = await appTester(dynamic, bundle({ project_id: PROJECT_ID, entity_type: 'customer' }));

    expect(result.map((field) => field.key)).toEqual([
      'property_account_number',
      'property_credit_limit',
      'property_tier',
      'property_status',
      'property_shipping_rules',
    ]);
  });
});

describe('Updated Record', () => {
  const poll = (items) =>
    lodge()
      .get('/api/ontology/entities/page')
      .query(pageQuery('updated_at:desc'))
      .reply(200, page(items));

  const run = () =>
    appTester(App.triggers.updatedRecord.operation.perform, bundle({ project_id: PROJECT_ID }));

  it('emits one id per record change, most recently updated first', async () => {
    poll([
      row(SECOND, 'Lakeshore Fabrication', { region: 'North' }, { updated_at: '2026-11-21T10:00:00Z' }),
      row(FIRST, 'Acme', {}, { updated_at: '2026-11-20T10:00:00Z' }),
    ]);

    const result = await run();

    expect(result.map((record) => record.entity_id)).toEqual([SECOND, FIRST]);
    expect(result.map((record) => record.id)).toEqual([
      `${SECOND}:2026-11-21T10:00:00Z`,
      `${FIRST}:2026-11-20T10:00:00Z`,
    ]);
    expect(result[0].updated_at).toBe('2026-11-21T10:00:00Z');
  });

  it('keeps the id for an unchanged record and changes it for each edit, even back to an earlier value', async () => {
    poll([row(FIRST, 'Acme', { region: 'North' }, { updated_at: '2026-11-20T10:00:00Z' })]);
    const [before] = await run();

    poll([row(FIRST, 'Acme', { region: 'North' }, { updated_at: '2026-11-20T10:00:00Z' })]);
    const [unchanged] = await run();

    poll([row(FIRST, 'Acme', { region: 'South' }, { updated_at: '2026-11-20T11:00:00Z' })]);
    const [edited] = await run();

    poll([row(FIRST, 'Acme', { region: 'North' }, { updated_at: '2026-11-20T12:00:00Z' })]);
    const [revertedValue] = await run();

    expect(unchanged.id).toBe(before.id);
    expect(new Set([before.id, edited.id, revertedValue.id]).size).toBe(3);
    expect(revertedValue.entity_id).toBe(FIRST);
  });
});
