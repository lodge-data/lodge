# Google Workspace OIDC

This guide sets up single sign-on with Google Workspace so
operators and researchers sign in with their existing Google
accounts. After setup, the login screen shows a **Sign in with
SSO** button that redirects to Google's consent screen.

## Prerequisites

- Admin access to a Google Cloud project (or the ability to create
  one). This can be the same project you use for the Google Drive
  connector, or a separate one.
- Your Lodge deployment's public URL (e.g.
  `https://lodge.acme.com`).

## 1. Create an OAuth 2.0 client

1. Go to [Google Cloud credentials](https://console.cloud.google.com/apis/credentials).
2. Select (or create) a project.
3. Click **Create credentials → OAuth client ID**.
4. Choose **Web application**. Name it `Lodge SSO`.
5. Under **Authorized redirect URIs**, add:

   ```
   https://YOUR-LODGE-HOST/api/auth/oidc/callback
   ```

   This is different from the Drive connector's redirect URI.
   OIDC uses `/api/auth/oidc/callback`; Drive uses
   `/api/connectors/oauth/google_drive/callback`. They can share
   the same GCP project and OAuth client, or use separate ones.

6. Click **Create**. Copy the **Client ID** and **Client secret**.

### Can I reuse the Drive connector's OAuth client?

Yes. If you already created a client for the
Google Drive connector, you can
add the OIDC redirect URI as an additional authorized redirect
URI on the same client. Then use the same client ID and secret for
both `LODGE_OIDC_CLIENT_ID` and
`LODGE_GOOGLE_DRIVE_CLIENT_ID`. The scopes are different (OIDC
uses `openid email profile`; Drive uses `drive.readonly`) but
Google's OAuth server handles multi-scope clients fine.

## 2. Configure Lodge

Add these to your `.env`:

```shell
LODGE_OIDC_ENABLED=true
LODGE_OIDC_PROVIDER_URL=https://accounts.google.com
LODGE_OIDC_CLIENT_ID=<paste Client ID>
LODGE_OIDC_CLIENT_SECRET=<paste Client secret>
LODGE_OIDC_REDIRECT_URI=https://YOUR-LODGE-HOST/api/auth/oidc/callback
```

Restart the api container:

```shell
docker compose restart api
```

## 3. First login

Navigate to your Lodge URL. The login page now shows **Sign in
with SSO**. Click it — you are redirected to Google's account
picker, then back to Lodge.

On first SSO login, Lodge creates a user record with:

- Email from the Google account
- Display name from the Google profile
- `auth_provider = "oidc"`
- `is_admin = false` (promote via Admin → Users)

The seeded local admin (`admin@lodge.local`) still works for
break-glass access even with OIDC enabled.

## Restricting login to your Workspace

By default, any Google account (including personal `@gmail.com`
accounts) can sign in. To restrict to your org:

1. In the Google Cloud Console, open the OAuth consent screen
   settings.
2. Set **User type** to **Internal**. This limits consent to users
   in your Google Workspace domain.

If your GCP project is not associated with a Workspace (e.g. a
personal project), Internal is not available. In that case, add
your allowed users manually in the **Test users** section of the
consent screen.

## Troubleshooting

**Login redirects to Google then loops back to the Lodge login
page with no error.**
The redirect URI in `.env` doesn't match the one registered on
the GCP OAuth client. They must match exactly — scheme, host,
port, path.

**"Error 400: redirect_uri_mismatch" from Google.**
Same cause as above. Copy the URI from the error message and
compare character-by-character with what's in the GCP console.

**Users sign in but get a blank screen.**
Check the browser console for a CORS error. The
`LODGE_FRONTEND_URL` setting in `.env` must match the URL the
browser sees (including port). For production this is typically
the same as the OIDC redirect URI's host.

**I want to disable OIDC and go back to local auth.**
Set `LODGE_OIDC_ENABLED=false` in `.env` and restart the api.
The login page reverts to the email/password form. Existing OIDC
users can no longer sign in until you either re-enable OIDC or
set a password for them via the API.

## Env var reference

| Variable | Required | Default | Description |
|---|---|---|---|
| `LODGE_OIDC_ENABLED` | No | `false` | Set to `true` to enable OIDC |
| `LODGE_OIDC_PROVIDER_URL` | When enabled | — | OIDC issuer URL. Google: `https://accounts.google.com` |
| `LODGE_OIDC_CLIENT_ID` | When enabled | — | OAuth client ID |
| `LODGE_OIDC_CLIENT_SECRET` | When enabled | — | OAuth client secret |
| `LODGE_OIDC_REDIRECT_URI` | When enabled | — | Must match the GCP console entry exactly |
