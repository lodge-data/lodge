'use strict';

const { App, PROJECT_ID, appTester, bundle, lodge, mockOntology, row } = require('./helpers');

const ENTITY_ID = '33333333-3333-4333-8333-333333333333';
const create = App.creates.createRecord.operation;
const update = App.creates.updateRecord.operation;

describe('Create Record', () => {
  it('builds input fields from the record type properties', async () => {
    mockOntology();
    const dynamic = create.inputFields.find((field) => typeof field === 'function');

    const result = await appTester(dynamic, bundle({ project_id: PROJECT_ID, entity_type: 'customer' }));

    expect(result).toEqual([
      { key: 'property_account_number', label: 'Account Number', type: 'string', required: true },
      { key: 'property_credit_limit', label: 'Credit Limit', type: 'integer', required: false },
      {
        key: 'property_tier',
        label: 'Tier',
        type: 'string',
        required: false,
        choices: [
          { value: 'gold', sample: 'gold', label: 'gold' },
          { value: 'silver', sample: 'silver', label: 'silver' },
        ],
      },
      expect.objectContaining({ key: 'property_status', label: 'Status', required: false }),
      expect.objectContaining({ key: 'property_shipping_rules', type: 'text', required: false }),
    ]);
  });

  it('posts the record with typed, dated and free-form properties', async () => {
    mockOntology();
    lodge()
      .post('/api/ontology/entities', {
        project_id: PROJECT_ID,
        entity_type: 'customer',
        canonical_name: 'Badger Steel Supply',
        properties: {
          account_number: 'C-10482',
          shipping_rules: { dock: 4 },
          status: { value: 'active', valid_from: '2026-11-01T00:00:00Z' },
          region: 'Midwest',
        },
        context_summary: 'Structural steel distributor.',
      })
      .reply(201, {
        ...row(ENTITY_ID, 'Badger Steel Supply', {
          account_number: 'C-10482',
          shipping_rules: { dock: 4 },
          region: 'Midwest',
        }),
        created: true,
        stored: { properties: ['account_number', 'region', 'shipping_rules'], timeseries_observations: [] },
        hints: [],
      });

    const result = await appTester(
      create.perform,
      bundle({
        project_id: PROJECT_ID,
        entity_type: 'customer',
        name: 'Badger Steel Supply',
        summary: 'Structural steel distributor.',
        property_account_number: 'C-10482',
        property_credit_limit: '',
        property_shipping_rules: '{"dock": 4}',
        property_status: 'active',
        effective_date: '2026-11-01T00:00:00Z',
        other_properties: { region: 'Midwest' },
      }),
    );

    expect(result).toMatchObject({
      id: ENTITY_ID,
      entity_id: ENTITY_ID,
      name: 'Badger Steel Supply',
      created: true,
      property_region: 'Midwest',
      property_shipping_rules: '{"dock":4}',
    });
  });

  it('refuses a history-kept property without an effective date before calling Lodge', async () => {
    mockOntology();

    await expect(
      appTester(
        create.perform,
        bundle({
          project_id: PROJECT_ID,
          entity_type: 'customer',
          name: 'Badger Steel Supply',
          property_status: 'active',
        }),
      ),
    ).rejects.toThrow('Set Effective Date');
  });

  it('refuses a property set twice', async () => {
    mockOntology();

    await expect(
      appTester(
        create.perform,
        bundle({
          project_id: PROJECT_ID,
          entity_type: 'customer',
          name: 'Badger Steel Supply',
          property_account_number: 'C-1',
          other_properties: { account_number: 'C-2' },
        }),
      ),
    ).rejects.toThrow('account_number is set both in its own field and in Other Properties');
  });

  it('refuses JSON properties that do not parse', async () => {
    mockOntology();

    await expect(
      appTester(
        create.perform,
        bundle({
          project_id: PROJECT_ID,
          entity_type: 'customer',
          name: 'Badger Steel Supply',
          property_shipping_rules: '{dock: 4',
        }),
      ),
    ).rejects.toThrow('Shipping Rules must be valid JSON.');
  });

  it('names the existing record when Lodge refuses a duplicate', async () => {
    // No property is set, so the step must not read the record type.
    lodge()
      .post('/api/ontology/entities')
      .reply(409, {
        detail: {
          message: "An entity of type 'customer' named 'Acme' already exists, so a second one is refused.",
          entity_ids: [ENTITY_ID],
        },
      });

    await expect(
      appTester(
        create.perform,
        bundle({ project_id: PROJECT_ID, entity_type: 'customer', name: 'Acme' }),
      ),
    ).rejects.toThrow(`already exists, so a second one is refused. Existing record: ${ENTITY_ID}.`);
  });
});

describe('Update Record', () => {
  const profile = (properties) => ({
    id: '44444444-4444-4444-8444-444444444444',
    entity_id: ENTITY_ID,
    display_name: 'Badger Steel Supply',
    summary: 'Structural steel distributor.',
    properties,
    claim_groups: [],
    conflicts: [],
    provenance_summary: {},
    source_counts: {},
    freshness: { status: 'fresh' },
    user_edits: { fields: ['properties.region'], last_edited_at: '2026-11-22T15:04:05Z' },
    generated_fields: {},
    projection_run_id: null,
    stored: { properties: ['region'], timeseries_observations: [] },
    hints: [],
  });

  it('patches the profile and marks replaced flat values as corrections', async () => {
    mockOntology();
    lodge()
      .patch(`/api/ontology/entities/${ENTITY_ID}/profile`, {
        display_name: 'Badger Steel Supply',
        aliases: ['Badger Steel'],
        properties: {
          credit_limit: 300000,
          status: { value: 'on_hold', valid_from: '2026-11-20T00:00:00Z' },
          region: 'Midwest',
        },
        corrects: ['credit_limit', 'region'],
      })
      .reply(200, profile({ credit_limit: 300000, region: 'Midwest', status: 'on_hold' }));

    const result = await appTester(
      update.perform,
      bundle({
        project_id: PROJECT_ID,
        entity_type: 'customer',
        entity_id: ENTITY_ID,
        name: 'Badger Steel Supply',
        aliases: ['Badger Steel'],
        property_credit_limit: 300000,
        property_status: 'on_hold',
        effective_date: '2026-11-20T00:00:00Z',
        other_properties: { region: 'Midwest' },
      }),
    );

    expect(result).toEqual({
      id: ENTITY_ID,
      entity_id: ENTITY_ID,
      project_id: PROJECT_ID,
      entity_type: 'customer',
      name: 'Badger Steel Supply',
      summary: 'Structural steel distributor.',
      properties: { credit_limit: 300000, region: 'Midwest', status: 'on_hold' },
      property_credit_limit: 300000,
      property_region: 'Midwest',
      property_status: 'on_hold',
    });
  });

  it('sends no corrections when replacing values is turned off', async () => {
    mockOntology();
    lodge()
      .patch(`/api/ontology/entities/${ENTITY_ID}/profile`, { properties: { region: 'South' } })
      .reply(200, profile({ region: 'South' }));

    await appTester(
      update.perform,
      bundle({
        project_id: PROJECT_ID,
        entity_type: 'customer',
        entity_id: ENTITY_ID,
        other_properties: { region: 'South' },
        replace_values: 'false',
      }),
    );
  });

  it('refuses an update with nothing to change', async () => {
    // No property is set, so the step must not read the record type.

    await expect(
      appTester(
        update.perform,
        bundle({ project_id: PROJECT_ID, entity_type: 'customer', entity_id: ENTITY_ID }),
      ),
    ).rejects.toThrow('Set at least one of Name, Summary, Aliases or a property to update.');
  });

  it("surfaces Lodge's 403 detail for restricted properties", async () => {
    mockOntology();
    lodge()
      .patch(`/api/ontology/entities/${ENTITY_ID}/profile`)
      .reply(403, {
        detail: "one or more of the properties 'credit_limit' is restricted and cannot be edited",
      });

    await expect(
      appTester(
        update.perform,
        bundle({
          project_id: PROJECT_ID,
          entity_type: 'customer',
          entity_id: ENTITY_ID,
          property_credit_limit: 1,
        }),
      ),
    ).rejects.toThrow("one or more of the properties 'credit_limit' is restricted and cannot be edited");
  });
});
