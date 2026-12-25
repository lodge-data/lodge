# ZoomInfo

ZoomInfo has two parts with very different costs, and Lodge keeps them apart.

- **Saved searches** are free. Each sync runs the searches in the connection and
  lands the matches in tables. ZoomInfo's search returns names, titles, company,
  and flags such as `hasEmail`, never the email or phone itself.
- **Enrich contacts** spends ZoomInfo credits (one per contact) and returns the
  contact details. It is a write, so it never runs during a sync. It goes
  through the same approval, per-action grant, and receipt path as every other
  write, and a per-connection limit caps each run.

Lodge uses ZoomInfo's Enterprise API at `https://api.zoominfo.com`
(`/authenticate`, `/search/contact`, `/search/company`, `/enrich/contact`,
`/lookup/usage`). ZoomInfo documents this API as legacy and in the process of
being deprecated in favor of its newer API, so plan for a migration when
ZoomInfo announces a date.

## Connect

The connection form has a guided walkthrough. In short, an administrator opens
ZoomInfo's Admin Portal and either

1. enables **API Access** for a user (Admin Portal, then User Management, then
   Users, select the user, turn on API Access, Save), and Lodge signs in with
   that user's email and password, or
2. selects **Generate New Token** (Admin Portal, then Integrations, then API &
   Webhooks), which shows a client ID and a private key once, and Lodge signs in
   with the user's email, the client ID, and the key.

API access is part of ZoomInfo's Enterprise API package. If those pages are
missing, ZoomInfo's account manager has to enable it.

Lodge signs in once and reuses ZoomInfo's token, which lasts 60 minutes. It
renews the token after 55 minutes (ZoomInfo's guidance), and immediately if
ZoomInfo answers an API request with HTTP 401, then repeats that request once.
ZoomInfo allows one sign-in per second, so signing in is serialized. A
rejected sign-in is reported as a reconnect problem and is not retried.

Credentials are encrypted. The password and private key are masked and never
returned or logged.

## Saved searches

`Saved searches` holds JSON, a list of searches:

```json
[
  {
    "name": "Directors in Madison",
    "type": "contact",
    "filters": {"managementLevel": "directors", "zipCode": "53703", "zipCodeRadiusMiles": "25"}
  },
  {"name": "Universities", "type": "company", "filters": {"companyName": "University"}}
]
```

`type` is `contact` or `company`. `filters` uses ZoomInfo's own search field
names (see the Contact Search and Company Search inputs in ZoomInfo's API
documentation). Lodge sets the page size (100, ZoomInfo's maximum) and page, so
`rpp` and `page` are refused. If ZoomInfo rejects a field, the sync fails with
ZoomInfo's reason. Names must be unique, because each search fills its own
table, `ZoomInfo <name>`, keyed by the ZoomInfo `id`.

Each sync reads every page of every search. Rows commit in batches of up to
5,000 rows or 16 MiB, and the next sync reads again from the start. Matches that
later stop matching stay in the table until removed in Lodge. ZoomInfo refuses
to page past a fixed depth. When a search matches more than ZoomInfo will page
through, the sync fails and says to add filters. Lodge never saves a partial
result as if it were complete.

The table `ZoomInfo Enriched Contacts` is always present. It lists every
contact this ZoomInfo account has had enriched through Lodge, built from the
write receipts, with the returned fields and an `enrichedAt` time.

## Enrich contacts

Choose **Write to a connected app** as a pipeline step or an object action's
execution adapter, select the ZoomInfo connection, record type `Contact`, and
operation `enrich`. The record is a list of ZoomInfo contact ids, for example
the `id` column of a search table:

```json
{"person_ids": ["100000001", "100000002"]}
```

- **Preview.** Before anyone approves, the step states how many contacts will be
  enriched and the most credits it can spend, for example "Enrich 2 contacts in
  ZoomInfo. This spends up to 2 ZoomInfo credits." ZoomInfo charges one credit
  per contact redeemed, nothing for a contact it cannot match, and nothing for a
  contact the account already redeemed in the last 12 months.
- **Limit.** `Most contacts to enrich per run` (default 25, 1 to 1,000) caps how
  many ids one write may name. A larger batch is refused whole, both in the
  preview and again when it is sent, and nothing is spent.
- **Approval.** The write needs the connection's `zoominfo.Contact.enrich` grant,
  shown as "Spend ZoomInfo credits to enrich contacts". New connections are
  read-only, so searches work without it.
- **Fields.** `Fields to return when enriching` lists ZoomInfo output fields. The
  default is id, name, email, phone, mobile phone, job title, and company. Fields
  outside the subscription are refused by ZoomInfo with its reason.

Lodge sends one enrich request per contact. Each contact has its own receipt,
keyed by the ZoomInfo account and the contact id. A retried run, an overlapping
batch, a batch that failed halfway, or a second connection to the same ZoomInfo
account therefore never requests a contact it already redeemed. A contact with
no match is recorded as unmatched, costs nothing, and is not requested again.
The write returns `requested_count`, `matched_count`, `unmatched_person_ids`,
and the matched `contacts` with every returned field.

ZoomInfo's `Exceeded the max limit to enrich new Contacts or Companies` and
subscription errors fail the write with ZoomInfo's reason kept on the receipt.

## Errors and support

HTTP 401 from sign-in is an authentication failure, 403 a permission or
subscription problem, 429 a rate limit (reads honor `Retry-After` up to five
times, then the sync fails as rate limited), 400 a configuration problem such as
an invalid filter, and 5xx an upstream error. Failed sync jobs keep ZoomInfo's
complete response encrypted in `diagnostics_encrypted`, and failed write
receipts keep it in `last_failure`. Writes are sent once and never retried by
Lodge, except the single repeat after a 401.
