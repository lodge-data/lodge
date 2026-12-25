# Broadcast messages

The Broadcast page lets admins send banner messages that appear
at the top of every user's workspace. Use it for maintenance
notices, policy updates, or other deployment-wide announcements.

## Creating a message

1. Go to **Admin → Broadcast**.
2. Click **New message**.
3. Fill in:
   - **Title**: short heading shown in the banner (e.g. "Planned
     maintenance")
   - **Body**: the full message. Supports plain text; no Markdown
     or HTML.
   - **Priority**: `info` (blue), `warning` (yellow), or
     `critical` (red). Controls the banner color.
   - **Expires at** (optional): when the message should
     auto-dismiss. Leave blank for indefinite.
4. Click **Send**.

The message appears immediately for all logged-in users. New
sessions see it on their next page load.

## Dismissing a message

Users can dismiss a broadcast by clicking the X on the banner.
Dismissed messages don't reappear for that user. Admins can
delete a message from the Broadcast page to remove it for
everyone.

## Use cases

- **Planned maintenance**: send a `warning`-priority message 24h
  before a deploy window. Set `expires_at` to the maintenance
  start time so it auto-clears.
- **Data source change**: notify users that a connector was
  re-scoped or disconnected.
- **Policy update**: communicate a new data retention policy or
  usage quota change.
