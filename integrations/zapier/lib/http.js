'use strict';

const BASE_URL = 'https://lodgeplatform.com';
const OAUTH_PREFIX = `${BASE_URL}/api/oauth/`;

const isOAuthEndpoint = (url) => typeof url === 'string' && url.startsWith(OAUTH_PREFIX);

// The access token goes only to Lodge's API, never to the OAuth endpoints
// (which authenticate the client instead) or to any other host.
const includeBearerToken = (request, z, bundle) => {
  const token = bundle.authData && bundle.authData.access_token;
  const toLodgeApi = typeof request.url === 'string' && request.url.startsWith(`${BASE_URL}/api/`);
  if (token && toLodgeApi && !isOAuthEndpoint(request.url)) {
    request.headers = request.headers || {};
    request.headers.Authorization = `Bearer ${token}`;
  }
  return request;
};

const parseBody = (content) => {
  if (typeof content !== 'string' || content === '') {
    return null;
  }
  try {
    return JSON.parse(content);
  } catch (error) {
    return null;
  }
};

const validationMessage = (item) => {
  const location = Array.isArray(item.loc)
    ? item.loc.filter((part) => part !== 'body' && part !== 'query').join('.')
    : '';
  return location ? `${location}: ${item.msg}` : String(item.msg);
};

// Lodge answers with FastAPI's `detail` (a string, a validation list, or an
// object carrying `message` and `entity_ids`), and the OAuth endpoints answer
// with RFC 6749 `error` / `error_description`.
const describeError = (body, status) => {
  if (body && typeof body.error_description === 'string') {
    return body.error_description;
  }
  const detail = body ? body.detail : undefined;
  if (typeof detail === 'string' && detail) {
    return detail;
  }
  if (Array.isArray(detail) && detail.length) {
    return detail.map(validationMessage).join('; ');
  }
  if (detail && typeof detail === 'object') {
    const message = typeof detail.message === 'string' ? detail.message : JSON.stringify(detail);
    const ids = Array.isArray(detail.entity_ids) ? detail.entity_ids : [];
    return ids.length ? `${message} Existing record: ${ids.join(', ')}.` : message;
  }
  return `Lodge returned HTTP ${status}.`;
};

const errorCode = (body, status) =>
  body && typeof body.error === 'string' ? body.error : `http_${status}`;

const handleErrors = (response, z) => {
  if (response.status < 400) {
    return response;
  }
  const body = parseBody(response.content);
  const message = describeError(body, response.status);
  const url = response.request && response.request.url;
  if (response.status === 401 && !isOAuthEndpoint(url)) {
    throw new z.errors.RefreshAuthError(message);
  }
  throw new z.errors.Error(message, errorCode(body, response.status), response.status);
};

module.exports = {
  BASE_URL,
  describeError,
  handleErrors,
  includeBearerToken,
};
