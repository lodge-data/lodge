'use strict';

const nock = require('nock');

const { App, BASE_URL, appTester, bundle, lodge } = require('./helpers');

const { oauth2Config } = App.authentication;

describe('authentication', () => {
  it('asks Lodge for the scopes the operations need, with PKCE and auto refresh', () => {
    expect(App.authentication.type).toBe('oauth2');
    expect(oauth2Config.enablePkce).toBe(true);
    expect(oauth2Config.autoRefresh).toBe(true);
    expect(oauth2Config.authorizeUrl.url).toBe(`${BASE_URL}/api/oauth/authorize`);
    expect(oauth2Config.authorizeUrl.params).toEqual({
      client_id: '{{process.env.CLIENT_ID}}',
      state: '{{bundle.inputData.state}}',
      redirect_uri: '{{bundle.inputData.redirect_uri}}',
      response_type: 'code',
      scope: 'read:projects read:entities write:entities',
    });
  });

  it('exchanges the code with the PKCE verifier and the client secret in the form body', async () => {
    nock(BASE_URL)
      .post('/api/oauth/token', (body) => {
        expect(body).toEqual({
          grant_type: 'authorization_code',
          code: 'lac_code',
          redirect_uri: 'https://zapier.com/dashboard/auth/oauth/return/App123CLIAPI/',
          code_verifier: 'v'.repeat(64),
          client_id: 'lmc_zapier_test',
          client_secret: 'lcs_zapier_test',
        });
        return true;
      })
      .matchHeader('content-type', /application\/x-www-form-urlencoded/)
      .matchHeader('authorization', (value) => value === undefined)
      .reply(200, {
        access_token: 'exk_new',
        token_type: 'Bearer',
        expires_in: 3600,
        refresh_token: 'lrt_new',
        scope: 'read:entities read:projects write:entities',
      });

    const result = await appTester(oauth2Config.getAccessToken, {
      inputData: {
        code: 'lac_code',
        redirect_uri: 'https://zapier.com/dashboard/auth/oauth/return/App123CLIAPI/',
        code_verifier: 'v'.repeat(64),
      },
    });

    expect(result).toEqual({
      access_token: 'exk_new',
      refresh_token: 'lrt_new',
      expires_in: 3600,
    });
  });

  it('refreshes with the stored refresh token and keeps the rotated one', async () => {
    nock(BASE_URL)
      .post('/api/oauth/token', {
        grant_type: 'refresh_token',
        refresh_token: 'lrt_refresh_test',
        client_id: 'lmc_zapier_test',
        client_secret: 'lcs_zapier_test',
      })
      .reply(200, {
        access_token: 'exk_rotated',
        token_type: 'Bearer',
        expires_in: 3600,
        refresh_token: 'lrt_rotated',
        scope: 'read:entities read:projects write:entities',
      });

    const result = await appTester(oauth2Config.refreshAccessToken, bundle());

    expect(result).toEqual({
      access_token: 'exk_rotated',
      refresh_token: 'lrt_rotated',
      expires_in: 3600,
    });
  });

  it("reports a refused refresh with Lodge's description", async () => {
    nock(BASE_URL).post('/api/oauth/token').reply(400, {
      error: 'invalid_grant',
      error_description: 'The connection expired or was revoked',
    });

    await expect(appTester(oauth2Config.refreshAccessToken, bundle())).rejects.toThrow(
      'The connection expired or was revoked',
    );
  });

  it('tests the connection against /api/auth/me with the bearer token', async () => {
    const me = {
      user_id: 'a0000148-0000-4000-2000-000000000148',
      email: 'ops@badgersteel.com',
      display_name: 'Dana Ruiz',
      is_admin: false,
      principal_kind: 'user',
      tenant_id: 'a0000120-0000-4000-9000-000000000120',
    };
    lodge().get('/api/auth/me').reply(200, me);

    const result = await appTester(App.authentication.test, bundle());

    expect(result).toEqual(me);
  });

  it('labels the connection with the name and email', () => {
    const { connectionLabel } = App.authentication;
    expect(
      connectionLabel(null, { inputData: { display_name: 'Dana Ruiz', email: 'ops@badgersteel.com' } }),
    ).toBe('Dana Ruiz (ops@badgersteel.com)');
    expect(
      connectionLabel(null, {
        inputData: { display_name: 'ops@badgersteel.com', email: 'ops@badgersteel.com' },
      }),
    ).toBe('ops@badgersteel.com');
  });
});
