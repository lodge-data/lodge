'use strict';

const nock = require('nock');
const zapier = require('zapier-platform-core');

const App = require('../index');

const BASE_URL = 'https://lodgeplatform.com';
const PROJECT_ID = 'a0000136-0000-4000-9000-000000000136';
const TOKEN = 'exk_access_test';

const appTester = zapier.createAppTester(App);

const bundle = (inputData = {}, meta = {}) => ({
  authData: { access_token: TOKEN, refresh_token: 'lrt_refresh_test' },
  inputData,
  meta,
});

const lodge = () => nock(BASE_URL, { reqheaders: { authorization: `Bearer ${TOKEN}` } });

const row = (id, name, properties = {}, extra = {}) => ({
  id,
  entity_type: 'customer',
  canonical_name: name,
  mention_count: 3,
  created_at: '2026-11-01T12:00:00.000000Z',
  updated_at: '2026-11-20T08:30:00.000000Z',
  avatar_url: null,
  aliases: [],
  properties,
  source_documents: [],
  context_summary: '',
  merged_record_count: 1,
  profile: null,
  ...extra,
});

const page = (items, extra = {}) => ({
  items,
  limit: items.length,
  requested_limit: 100,
  effective_limit: 100,
  has_more: false,
  next_cursor: null,
  total: null,
  ...extra,
});

const effectiveOntology = (entityTypes) => ({
  project_id: PROJECT_ID,
  entity_types: entityTypes,
  relationship_types: [],
});

const customerType = {
  name: 'customer',
  display_name: 'Customer',
  source: 'project',
  library_id: 'a0000111-0000-4000-8000-000000000111',
  deprecated: false,
  properties: [
    { name: 'account_number', type: 'string', required: true },
    { name: 'credit_limit', type: 'number', integer: true },
    { name: 'tier', type: 'enum', enum_values: ['gold', 'silver'] },
    { name: 'status', type: 'string', temporal: true },
    { name: 'shipping_rules', type: 'json' },
  ],
  extras: {},
};

const mockOntology = (types = [customerType]) =>
  lodge()
    .get(`/api/projects/${PROJECT_ID}/ontology/effective`)
    .reply(200, effectiveOntology(types));

beforeAll(() => nock.disableNetConnect());
afterEach(() => {
  const pending = nock.pendingMocks();
  nock.cleanAll();
  if (pending.length) {
    throw new Error(`Unused HTTP mocks: ${pending.join(', ')}`);
  }
});
// Each test file loads its own nock, but Node's http module is shared by
// every file a worker runs: uninstall this file's interceptor when it ends.
afterAll(() => nock.restore());

module.exports = {
  App,
  BASE_URL,
  PROJECT_ID,
  TOKEN,
  appTester,
  bundle,
  customerType,
  lodge,
  mockOntology,
  page,
  row,
};
