# Custom domains

An organization can serve Lodge at its own hostname, such as
`app.yourcompany.com`, linked from its own website. People who open it see the
organization's branding, sign in with their Lodge account (or the
organization's own single sign-on), and can be taken straight into an app
published for them. Every read still goes through Lodge's access rules for
the person signed in.

Open **Admin → Custom domains**. Reading the page needs `tenant.settings.read`;
adding, verifying and changing domains needs `tenant.settings.write`.

## Add and verify a domain

1. Under **Add a domain**, enter the hostname (`app.yourcompany.com`) and
   select **Add**. A hostname starting with `ide.` or `www.` is refused: Lodge
   routes those names elsewhere.
2. Publish the two DNS records the domain's card shows, with your DNS
   provider:
   - a **TXT** record at `_lodge-verify.<hostname>` holding the token shown,
     which proves you control the name;
   - a **CNAME** from the hostname to the target shown, which sends its traffic
     to Lodge.
3. Select **Verify**. Lodge looks up the TXT record. Until it matches, the
   domain is not trusted for anything: its requests are treated as an
   unknown host.

Once the CNAME resolves to Lodge, Lodge issues the domain's own HTTPS
certificate automatically, usually within ten minutes.

Keep the TXT record in place. Lodge re-checks it every day: a record missing at
one check shows a warning on the domain's card, and a record still missing at
the next check unverifies the domain, which stops it naming your organization
and stops its emailed links. A DNS outage on Lodge's side never unverifies a
domain. Selecting **Check again** re-runs the lookup at once.

## What the domain does

On a verified domain:

- **Branding.** The sign-in page uses the organization's name, logo and
  colors.
- **Only your organization's people.** Signing in, and every request after
  it, is limited to accounts that already belong to this organization. A
  session from any other organization, from Lodge's own address, or planted
  from another subdomain is refused with "This session belongs to a different
  organization." Signing in here never adds anyone to your organization:
  accounts join it through your administrators, invitations or your own
  identity provider. Lodge platform administrators sign in at the Lodge
  address, never here.
- **Cookies** are scoped to this exact hostname.
- **Single sign-on.** If the organization has its own OpenID Connect
  provider, the sign-in page offers it, and the provider returns to this
  domain. Register `https://<hostname>/api/auth/oidc/callback` as a redirect
  URI with your provider. The deployment-wide SSO and SAML options are not
  offered on a custom domain, because they return to the Lodge address.
- **Passkeys** belong to the hostname they were created on. A passkey made on
  the Lodge address does not work on your domain, and the reverse. People who
  use both register a passkey on each, or use an authenticator app code.

## Open an app or the Apps page from the domain

A path of the domain (`/` or `/<name>`) can open the organization's **Apps
page**, or one app directly.

The Apps page lists, for each visitor, the apps they can open: members see the
organization's apps that admit them and the apps of their projects, and
invited guests see the apps they were granted (see
[public apps](../api/public-apps.md#the-apps-page)). Guests sign in on the
page itself. To use it, enter the path under **What this domain opens**,
choose **Apps page**, and select **Save**. It needs nothing published.

To open one app instead:

1. In the app's App Workspace, publish it with **People in your organization,
   signed in to Lodge** (see
   [public apps](../api/public-apps.md#organization-access)).
2. On the domain's card, under **What this domain opens**, enter the path
   (`/` for the domain itself), choose the app, and select **Save**.

Visiting the path then signs the person in on this domain if needed and opens
the app's published version. Each person reads as themselves: records they do
not hold the keys for stay hidden, exactly as in Lodge. A path stops opening
the app as soon as the app is revoked or published with another kind of
access; the card then marks it **Not published for the organization**. Paths
Lodge itself uses (`/login`, `/projects`, `/a`, `/apps`, `/api` and the like)
cannot be chosen.

## Emailed links

On a verified domain, **Use for emailed links** makes invitations, password
setup and guest sign-in emails link to this domain instead of the Lodge
address. Because those links carry sign-in secrets, turning it on needs
`tenant.user.manage`, and Lodge first fetches a one-time proof from
`https://<hostname>/api/custom-domain-proof/...` that only this deployment can
answer: a domain without its certificate yet, or routed anywhere else, is
refused. One domain per organization can be chosen; unverifying the domain
turns it off.

If an app that a path opens is switched from organization access to "anyone
with the link", Lodge issues it a new link, because the old one was listed by
the domain to every visitor.
