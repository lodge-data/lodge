'use strict';

const { App, PROJECT_ID, appTester, bundle, lodge } = require('./helpers');

const { describeError } = require('../lib/http');

const poll = () => appTester(App.triggers.newRecord.operation.perform, bundle({ project_id: PROJECT_ID }));
const pageRequest = () => lodge().get('/api/ontology/entities/page').query(true);

describe('error mapping', () => {
  it('asks Zapier to refresh the token on 401', async () => {
    pageRequest().reply(401, { detail: 'API key expired' });

    await expect(poll()).rejects.toMatchObject({ name: 'RefreshAuthError' });
  });

  it("surfaces the 403 detail", async () => {
    pageRequest().reply(403, { detail: 'You do not have access to records in this project' });

    await expect(poll()).rejects.toThrow('You do not have access to records in this project');
  });

  it('surfaces 422 validation errors with their fields', async () => {
    pageRequest().reply(422, {
      detail: [
        { loc: ['query', 'project_id'], msg: 'Input should be a valid UUID', type: 'uuid_parsing' },
      ],
    });

    await expect(poll()).rejects.toThrow('project_id: Input should be a valid UUID');
  });

  it('surfaces a plain 422 detail', async () => {
    pageRequest().reply(422, { detail: 'cursor and offset cannot be combined' });

    await expect(poll()).rejects.toThrow('cursor and offset cannot be combined');
  });

  it('falls back to the status when Lodge sends no detail', () => {
    expect(describeError(null, 502)).toBe('Lodge returned HTTP 502.');
  });
});
