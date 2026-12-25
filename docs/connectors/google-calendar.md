# Google Calendar

Google Calendar is available as a source connector, a pipeline writeback
destination, and a governed object action. A connection reads events from the
calendars you choose into a table and creates, updates, or cancels events after
review. Events written to a person's calendar reach their phone through
Google's own calendar sync.

## What you need before you start

- A Google account whose calendars the connection will read or write.
- Lodge operators enable the **Google Calendar API** on the Google OAuth client
  that the Drive and Gmail connectors already use, and add the Calendar
  connector's redirect URI. See [provider sign-in apps](oauth-apps.md).

## Connecting an account

Add a **Google Calendar** connection and sign in. Lodge requests two scopes:
`calendar.events` (read and write events on calendars the account can reach)
and `calendar.calendarlist.readonly` (list those calendars). After sign-in,
choose calendars in the picker. An empty selection reads every calendar on the
account's calendar list.

The connection form opens with a **How to connect** checklist that covers signing
in, the permission page, and choosing calendars. Nothing needs setting up
inside Google Calendar.

## Reading events

Each sync writes two tables:

- **Google Calendar calendars**, keyed by `id`, one row per chosen calendar
  with its name, time zone, and access role.
- **Google Calendar events**, keyed by `calendar_id` and `id`. Every field
  Google returns is kept. Nested values (start, end, attendees, recurrence) are
  complete JSON text. Recurring events are one row with their recurrence rule,
  plus one row per changed or cancelled occurrence.

The first sync of a calendar lists every event, including recently deleted
ones, and keeps Google's sync token. Later syncs send that token and receive
only changes. A deleted or cancelled event arrives with `status` set to
`cancelled`. Tokens are saved only after the tables commit, so a failed or
cancelled sync repeats the same changes.

When Google expires a sync token (HTTP 410), Lodge lists that calendar in full
again. Events the table still shows as active but Google no longer lists are
marked `cancelled` with `removed_after_full_resync` set, because their deletion
can no longer be observed directly. If a chosen calendar is no longer on the
account's calendar list, the sync fails and asks you to choose calendars again
rather than silently skipping it.

## Writing events

Choose **Write to a connected app**, the Google Calendar connection, record
type **Event**, and an operation. The connection's grant must allow
`google_calendar.Event.create`, `google_calendar.Event.update`, or
`google_calendar.Event.cancel`.

Every write states `sendUpdates`: `all` (Google emails every attendee),
`externalOnly` (only attendees outside the organizer's domain), or `none`.
There is no default, so a write never emails attendees by accident.
`calendarId` names the calendar and defaults to the account's primary
calendar.

**Create** takes Google event fields:

```json
{
  "calendarId": "primary",
  "sendUpdates": "all",
  "summary": "Autograph signing",
  "location": "Arena Club Level",
  "start": {"dateTime": "2026-11-14T13:00:00-06:00"},
  "end": {"dateTime": "2026-11-14T15:00:00-06:00"},
  "attendees": [{"email": "jordan@example.com"}]
}
```

Use `date` instead of `dateTime` for all-day events. Lodge chooses the event ID
from the write receipt, so a delivery that reached Google but timed out is
found by that ID and returned instead of creating a second event.

**Update** takes `eventId`, the reviewed `etag`, `sendUpdates`, and the fields
to change. Lodge sends the etag as `If-Match`. If anyone changed the event
since it was reviewed, Google refuses the update and Lodge asks for a fresh
review instead of overwriting their change.

**Cancel** takes `eventId`, the reviewed `etag`, and `sendUpdates`, and deletes
the event under the same `If-Match` check. An event that is already gone counts
as cancelled.

Writes return the confirmed event, including `id`, `etag`, `status`,
`htmlLink`, and `iCalUID`. Cancel returns `id` and `status`. Failures keep
Google's error message, reasons, and complete response on the write receipt.
Lodge never retries a write on its own.

## Purge

Purging the connection removes its tables and sync tokens. The next sync reads
each calendar in full.

References: [Calendar API synchronization](https://developers.google.com/calendar/api/guides/sync),
[Events resource](https://developers.google.com/calendar/api/v3/reference/events).
