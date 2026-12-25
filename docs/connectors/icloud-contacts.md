# iCloud Contacts connector

The iCloud Contacts connector reads an Apple Account's Contacts address
book through CardDAV and materializes the contacts as a Lodge DataTable.
It is intended for network-mapping workflows where people rows should
flow into enrichment, geocoding, ontology materialization, and entity
resolution pipelines.

Apple does not provide a general iCloud Contacts REST API for third-party
apps. Lodge uses the standards-based CardDAV endpoint and authenticates
with an Apple Account app-specific password.

## 1. Create an app-specific password

1. Sign in at `account.apple.com`.
2. Create an app-specific password for Lodge.
3. Keep the generated password available until the connector is saved.

Apple requires two-factor authentication for app-specific passwords. If
you reset your primary Apple Account password, Apple revokes existing
app-specific passwords and the connector credentials must be rotated.

Reference: [Apple Support: app-specific passwords](https://support.apple.com/102654).

## 2. Add the connector

In Lodge, go to **Admin -> Connectors -> Add connector** and choose
**iCloud Contacts**.

| Field | Required | Notes |
|---|---:|---|
| Apple Account email | Yes | The Apple Account that owns the iCloud Contacts address book. |
| App-specific password | Yes | Generated from `account.apple.com`; Lodge stores it encrypted. |
| CardDAV server URL | No | Defaults to `https://contacts.icloud.com/`. Use `https://contacts.icloud.com.cn/` for China-hosted accounts. Only iCloud Contacts CardDAV hosts are accepted. |
| Address book URL | No | Optional exact iCloud CardDAV address book URL. Leave blank for automatic discovery. |
| Address book name | No | Optional display-name filter when the account has multiple address books. |
| Contact limit | No | Maximum contacts to ingest per sync. Defaults to `10000`. |
| Materialize contacts table | No | Defaults on. Turn off only if you want text Documents instead of a DataTable. |

## 3. Sync behavior

Lodge discovers the account's CardDAV principal, finds the Contacts
address book, runs a CardDAV `addressbook-query`, and parses each vCard
into a people-shaped row. The default output is one DataTable named
`iCloud Contacts`, keyed by `contact_id`.

Rows include:

- name fields (`full_name`, `given_name`, `family_name`, nickname)
- organization and role fields
- primary email and phone columns
- full email, phone, address, and URL lists as display strings and JSON
- birthday, anniversary, notes, revision, ETag, and source CardDAV href
- photo presence and photo hash metadata, but not raw photo bytes

Each sync writes a full DataTable snapshot. That means deleted contacts
disappear from the active table on the next successful sync. The governed contact action creates a vCard in the selected address book using a new UUID, name and email.

## 4. Pipeline use

For network demos, use the connector as the first stage:

1. iCloud Contacts connector
2. Web enrichment transform
3. Geocoding transform
4. Tabular ontology materialization
5. Manual entity-resolution review

The connector declares `row_per_entity` as its default ontology shape,
so each contact row is a candidate person entity.

## Troubleshooting

**Authentication fails.**
Regenerate the app-specific password and rotate the connector
credentials. Use the generated app-specific password, not the primary
Apple Account password.

**No address book is found.**
Confirm iCloud Contacts is enabled for the Apple Account. If automatic
discovery fails, configure the exact CardDAV address book URL.

**The connector stops before all contacts appear.**
Increase the contact limit in connector settings. Very large address
books should use daily rather than tight hourly schedules because the
connector writes a full snapshot.
