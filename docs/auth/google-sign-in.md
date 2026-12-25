# Sign in with Google

Sign in with Google lets people sign in to Lodge, or sign up, with a Google
account. It is offered on Lodge hosts, not on an organization's custom domain,
and it works on every plan. It is a personal sign-in method, separate from an
organization's own single sign-on (see [Google Workspace OIDC](oidc-google.md)
for that), which stays the only way into an organization that has set one up.

## Which account a Google sign-in reaches

Lodge checks Google's ID token before it looks at any account: its RS256
signature against Google's published keys, the issuer, that it was issued to
Lodge's client, the nonce of this sign-in, and that Google verified the
email. The browser's state and PKCE verifier must match the sign-in it
started.

- **Already linked.** An account linked to the Google account (Google's stable subject ID) signs in, even if the Google account's email changed.
- **Not yet linked.** A password account with the same email is linked on its first Google sign-in, unless it is bound to an organization's OIDC or SAML provider or to Microsoft. Only an address Google controls links: a Gmail address, or a Google Workspace account on its own domain (the token's `hd` claim). A personal Google account registered on a work address can outlive its owner's mailbox, so it is refused with `email_not_owned` and the person signs in with their Lodge password instead.
- **On every sign-in**, linked or not, Lodge refuses an account that is deactivated, whose organization has set up its own single sign-on, or that has two-step verification (TOTP or passkey).
- **No account.** When self-serve signup is enabled, Lodge creates a new organization for that person (on the Growth trial, or the plan chosen on the pricing page), linked to their Google account, and opens its first page (see [Create a free workspace](../getting-started/create-free-workspace.md)). Without self-serve signup, the person is refused with `no_account`.

Every refusal sends the person back to the login page with a refusal code
(`signin_error=google_<code>`), which the page turns into a fixed message.
Each refusal is recorded in the audit log as `auth.google.rejected` with the
code, each first-time link as `auth.google.linked`, and each organization
created this way as `auth.google.signup`.

New organizations created this way share the email signup's hourly limit
per IP address (`signup_rate_limited`), and starting a Google sign-in is
limited per IP address as well.

The signup page can send `intent=signup`, `idea`, `use_case`, `plan`,
`interval`, `ref`, `utm_*` and `posthog_distinct_id` to
`/api/auth/google/authorize`. They are kept for the length of the sign-in and
used only when a new organization is created.

`intent=reauth` is a signed-in person confirming it is them before changing
their login email ([Changing a login email](email-change.md)). It starts only
from a live Lodge session, must come back as that same account, never creates
an organization or a new session, and returns to `/settings/account` with a
10-minute, single-use proof in the URL fragment. A refusal returns there with
`reauth_error=google_<code>`, for example `google_reauth_mismatch` when the
Google account belongs to someone else.

## Create the OAuth client in Google Cloud

1. In the Google Cloud console, open **APIs & Services**, then **OAuth consent screen**. Set the app to **External** and add only the `openid`, `email` and `profile` scopes.
2. Open **Credentials**, choose **Create credentials**, then **OAuth client ID**, with the type **Web application**.
3. Add the authorized redirect URI `https://<lodge host>/api/auth/google/callback`.
4. Copy the client ID and the client secret.

## Configure Lodge

| Setting | Value |
|---|---|
| `LODGE_GOOGLE_SIGNIN_CLIENT_ID` | The OAuth client ID |
| `LODGE_GOOGLE_SIGNIN_CLIENT_SECRET` | The OAuth client secret |
| `LODGE_FRONTEND_URL` | The public Lodge origin. It forms the redirect URI, so it must match the URI registered above. |

When both Google settings are set, the login page shows **Continue with
Google** (`GET /api/auth/oidc/config` reports `google_enabled`) and the
signup page shows it too (`GET /api/self-serve/providers`). When either one
is empty, the buttons and the `/api/auth/google/*` routes are off.
