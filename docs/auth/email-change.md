# Changing a login email

A person can change the email they sign in with, and a tenant administrator can
start that change for a member of their own organization. Both work the same
way: nothing changes until someone opens a link emailed to the new address.

## Self-service

Open the account menu in the top bar and choose **Account** (`/settings/account`).
Enter the new address and prove who you are:

- Accounts with a password enter their current password.
- Google-only or Microsoft-only accounts choose **Confirm with Google** or
  **Confirm with Microsoft**. Lodge sends them through that provider's sign-in
  and back to the page with a proof that lasts 10 minutes and works once. The
  provider sign-in must come back as the same Lodge account that started it,
  and it opens no new session. A different provider account is refused and the
  page says so.

Lodge emails a link to the new address. It expires after 24 hours. Until it is
opened, the account keeps signing in with the current email, and the page shows
the pending address with **Cancel change**. Starting another change replaces the
pending one, so only the newest link works.

## Administrator-started changes

An administrator with the `tenant.user.manage` capability chooses **Change login
email** on a member's row in **Admin → Users**. The member still has to open the
link sent to the new address. The administrator cannot set the address
directly, cannot change their own email this way (they use Account settings),
and cannot reach members of another organization (those return 404).

## Confirming

The link opens `/confirm-email`. On success Lodge:

1. Sets the new address as the login email and marks it verified.
2. Signs the account out everywhere: every access token, refresh token, and
   visible session row is revoked, including the browser that opened the link.
3. Invalidates outstanding password setup and reset links.
4. Writes an `auth.email_change.confirmed` audit event with the old and new
   addresses and whether an administrator started it.
5. Emails the old address a notice of the change. The notice has no link, so
   it cannot be used to quietly undo the change.

The page explains a failure when the link expired, was already used, was
cancelled or replaced, or the address now belongs to another account.

## Which accounts can change

| Account | Can change | Proof for self-service |
|---|---|---|
| Local (password) | Yes | Current password |
| Sign in with Google | Yes | Fresh Google sign-in |
| Sign in with Microsoft | Yes | Fresh Microsoft sign-in |
| Organization OIDC or SAML SSO | No | The identity provider owns the address |
| Deactivated | No | |

Google and Microsoft accounts are found by the provider's stable subject, not
by email, so changing the login email never disconnects the provider sign-in.
OIDC and SAML accounts are matched and updated by email from the identity
provider, so Lodge refuses the change and tells the person to change it there.

## Privacy and limits

- Addresses are lowercased the way login and signup store them.
- If another account already uses the new address, the request gets the same
  answer as any other. The new address receives a notice that it already has a
  Lodge account, not a link. This reveals nothing beyond what signup reveals.
- Only the SHA-256 hash of the link token is stored.
- Requests are limited to 10 per account per day and 30 per IP per hour.
  Confirmations are limited to 30 per IP per hour.
- Emails go through the platform's transactional sender. When no sender is
  configured the request fails with 503 and nothing is left pending.

## Endpoints

```
GET    /auth/email-change                    current email, proof method, pending change
POST   /auth/email-change                    start a change (new_email + current_password or reauth_token)
DELETE /auth/email-change                    cancel the pending change
POST   /auth/email-change/confirm            confirm with the emailed token
POST   /admin/users/{user_id}/email-change   administrator starts a change for a member
```

## Where to read more

- `backend/core/auth/email_change.py`: request, cancel, confirm, and re-auth proof rules
- `backend/api/auth_core_routes/email_change.py`: self-service and confirm routes
- `backend/api/admin_users/email_change.py`: administrator route
- `backend/modules/communications/email_change_email.py`: the three emails
- `backend/migrations/versions/0955_email_change_requests.py`: schema
