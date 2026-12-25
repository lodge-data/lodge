'use strict';

const { BASE_URL } = require('./lib/http');

// The scopes every operation of this integration needs. Lodge grants only
// what the person approves on its consent page, and a scope only narrows
// what the person's own project role allows.
const SCOPES = 'read:projects read:entities write:entities';
const TOKEN_URL = `${BASE_URL}/api/oauth/token`;
const FORM = { 'content-type': 'application/x-www-form-urlencoded' };

const tokenFields = (data) => ({
  access_token: data.access_token,
  refresh_token: data.refresh_token,
  expires_in: data.expires_in,
});

// Lodge registers this client with token_endpoint_auth_method
// client_secret_post, so the secret travels in the form body, never as Basic.
const getAccessToken = async (z, bundle) => {
  const response = await z.request({
    url: TOKEN_URL,
    method: 'POST',
    headers: FORM,
    body: {
      grant_type: 'authorization_code',
      code: bundle.inputData.code,
      redirect_uri: bundle.inputData.redirect_uri,
      code_verifier: bundle.inputData.code_verifier,
      client_id: process.env.CLIENT_ID,
      client_secret: process.env.CLIENT_SECRET,
    },
  });
  return tokenFields(response.data);
};

// Lodge rotates the refresh token on every use; the new one replaces the old.
const refreshAccessToken = async (z, bundle) => {
  const response = await z.request({
    url: TOKEN_URL,
    method: 'POST',
    headers: FORM,
    body: {
      grant_type: 'refresh_token',
      refresh_token: bundle.authData.refresh_token,
      client_id: process.env.CLIENT_ID,
      client_secret: process.env.CLIENT_SECRET,
    },
  });
  return tokenFields(response.data);
};

const test = async (z) => {
  const response = await z.request({ url: `${BASE_URL}/api/auth/me` });
  return response.data;
};

const connectionLabel = (z, bundle) => {
  const { display_name: name, email } = bundle.inputData;
  if (name && email && name !== email) {
    return `${name} (${email})`;
  }
  return email || name || 'Lodge';
};

module.exports = {
  type: 'oauth2',
  oauth2Config: {
    authorizeUrl: {
      url: `${BASE_URL}/api/oauth/authorize`,
      params: {
        client_id: '{{process.env.CLIENT_ID}}',
        state: '{{bundle.inputData.state}}',
        redirect_uri: '{{bundle.inputData.redirect_uri}}',
        response_type: 'code',
        scope: SCOPES,
      },
    },
    getAccessToken,
    refreshAccessToken,
    autoRefresh: true,
    enablePkce: true,
  },
  fields: [],
  test,
  connectionLabel,
};
