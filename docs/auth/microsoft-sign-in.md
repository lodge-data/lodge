# Sign in with Microsoft

Sign in with Microsoft lets people sign in to Lodge with a Microsoft work,
school or personal account. It is offered on Lodge hosts, not on an
organization's custom domain, and it works on every plan. It is separate from
an organization's own single sign-on (OIDC or SAML), which stays the only way
into an organization that has set one up. The Microsoft Marketplace landing
page uses the same app registration for its sign-in. Its billing calls use a
separate fulfillment app.

## Which account a Microsoft sign-in reaches

- **Already linked.** An account linked to the Microsoft identity signs in. Lodge keys the identity on the Entra tenant ID plus the object ID, so two Entra tenants never share a Lodge account.
- **Not yet linked.** An unlinked account is linked on its first Microsoft sign-in only when all of these hold:
  - Microsoft vouches for the email address. That means a personal Microsoft account, or a work account whose Entra tenant has verified the email's domain (the `xms_edov` claim).
  - The account is a password account, not one bound to an organization's OIDC or SAML provider.
- **On every sign-in**, linked or not, Lodge refuses an account that is deactivated, whose organization has set up its own single sign-on, or that has two-step verification (TOTP or passkey). A person who turns on two-step verification, or an organization that adds its own single sign-on, after the link was made closes the Microsoft route at once.
- **No account.** When self-serve signup is enabled and Microsoft vouches for the email, Lodge creates a new organization for that person (on the Growth trial, or the plan chosen on the pricing page), linked to their Microsoft account, and opens its first page (see [Create a free workspace](../getting-started/create-free-workspace.md)). An email Microsoft does not vouch for never creates or links an account. Without self-serve signup, the person is refused with `no_account` and joins through an invitation or a Microsoft Marketplace purchase.

Every refusal sends the person back to the login page with a refusal code,
which the page turns into a fixed message. The page never shows text taken
from the link, so a crafted link cannot put its own words on the login page.
Each refusal is also recorded in the audit log as `auth.microsoft.rejected`, together with the
refusal code. Each first-time link is recorded as `auth.microsoft.linked`, and
each organization created this way as `auth.microsoft.signup`.

New organizations created this way share the email signup's hourly limit
per IP address (`signup_rate_limited`), and starting a Microsoft sign-in is
limited per IP address as well.

The signup page can send `intent=signup`, the person's idea for their first
chat (`idea`), a starting use case (`use_case`), the plan chosen on the
pricing page (`plan` and `interval`), `ref`, `utm_*` and
`posthog_distinct_id` to `/api/auth/microsoft/authorize`. They are kept for
the length of the sign-in and used only when a new organization is created.

`intent=reauth` is a signed-in person confirming it is them before changing
their login email ([Changing a login email](email-change.md)). It starts only
from a live Lodge session, must come back as that same account, never creates
an organization or a new session, and returns to `/settings/account` with a
10-minute, single-use proof in the URL fragment. A refusal returns there with
`reauth_error=microsoft_<code>`, for example `microsoft_reauth_mismatch` when the
Microsoft account belongs to someone else.

## Register the app in Microsoft Entra ID

1. In the Entra admin center, go to **App registrations** and choose **New registration**.
2. Choose the supported account type **Accounts in any organizational directory and personal Microsoft accounts**.
3. Add two **Web** redirect URIs: `https://<lodge host>/api/auth/microsoft/callback` for the login page, and `https://<lodge host>/api/marketplace/microsoft/callback` for the Microsoft Marketplace landing page.
4. Under **Certificates & secrets**, create a client secret.
5. Under **Token configuration**, add the optional claims `email` and `xms_edov` to the **ID** token.
6. Leave **API permissions** at `User.Read`. Lodge asks for nothing more.

## Configure Lodge

| Setting | Value |
|---|---|
| `LODGE_MICROSOFT_SIGNIN_CLIENT_ID` | The app registration's Application (client) ID |
| `LODGE_MICROSOFT_SIGNIN_CLIENT_SECRET` | The client secret |
| `LODGE_FRONTEND_URL` | The public Lodge origin. It forms the redirect URI, so it must match the URI registered above. |

When both Microsoft settings are set, the login page shows **Sign in with
Microsoft**. When either one is empty, the button and the
`/api/auth/microsoft/*` routes are off.
