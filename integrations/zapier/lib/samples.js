'use strict';

const { flattenProperties } = require('./records');

const PROJECT_ID = 'a0000136-0000-4000-9000-000000000136';
const ENTITY_ID = 'a0000107-0000-4000-8000-000000000107';

const properties = {
  account_number: 'C-10482',
  credit_limit: 250000,
  region: 'Midwest',
  on_hold: false,
};

const record = {
  id: ENTITY_ID,
  entity_id: ENTITY_ID,
  project_id: PROJECT_ID,
  entity_type: 'customer',
  name: 'Badger Steel Supply',
  aliases: ['Badger Steel'],
  context_summary: 'Distributor of structural steel serving Wisconsin and Illinois.',
  mention_count: 14,
  created_at: '2026-10-02T14:21:07.512Z',
  updated_at: '2026-11-18T09:45:31.204Z',
  properties,
  ...flattenProperties(properties),
};

module.exports = { ENTITY_ID, PROJECT_ID, record };
