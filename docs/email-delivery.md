# Email delivery

Lodge supports personal sending accounts and tenant-wide defaults.

## Personal sending account

Every authenticated user can open the account menu and choose **Email
sending**, or visit `/settings/email-sender`.

The user chooses one provider:

- **Resend**: a personal Resend API key, a sender address on a domain verified
  in that Resend account, and an optional reply-to address.
- **Gmail**: one of the user's own Gmail connections (the same login the Gmail
  connector uses), plus an optional reply-to address. Nothing extra is stored:
  mail goes out through the Gmail API with that connection's OAuth sign-in.
  The connection must allow sending. Turn on **Allow sending** on the
  connection's page (Connections, then the Gmail login) and Google asks for the
  send permission. The From address is the mailbox Google reports for the
  login when it is chosen, never a typed value. A user with no Gmail connection
  is sent to **Connect Gmail** first.

Every personal Gmail send rechecks the connection: it must still belong to the
user, be active, allow sending, and be permitted by the organization's
connector policy. Turning sending off, revoking, or removing the connection
stops personal sends immediately, and a sign-in Google rejects marks the
connection as needing a reconnect.

The Resend key is encrypted at rest, write-only through the API, and scoped to
the authenticated user. The settings API reports only whether it is configured
and when it was last rotated. Use **Send test** to verify the selected
personal provider.

When an approved email operation does not pin a provider, Lodge sends through
the approving user's selected personal account. An incomplete selected account
fails visibly instead of silently falling back to another sender.

## Tenant-wide defaults

Tenant administrators can configure workspace fallbacks from **Email sending →
Workspace defaults** or **Admin → Integrations → Email delivery**. This surface
uses the request's tenant context; it does not expose the system administrator's
cross-tenant secret controls.

Workspace defaults support:

- Resend API key, from address, and optional reply-to.
- SMTP credentials, including Gmail address and App Password.

If the approving user has no personal provider, an unpinned email operation
uses the tenant's Resend default. Explicit operation configuration remains
authoritative: `provider: "resend"` first uses the approving user's Resend key
when present, and `provider: "smtp"` first uses the approving user's ready
Gmail connection, then the tenant credential. `provider: "gmail"` continues to
mean a project-scoped Gmail connector.

## Credential safety

- Secret plaintext is never returned after saving.
- Clearing the visible sender identity does not delete stored credentials.
- Clearing the personal sending account deletes that user's provider settings
  and credential bundle.
- User credentials are accepted only for the authenticated user's ID and
  current tenant.
