import VideoEmbed from '@site/src/components/VideoEmbed';

# API Key Rotation with Overlapping Validity

Lodge includes a credential-rotation workflow that lets operators replace an API key without an outage. The rotated key keeps admitting requests for a configurable grace window (default 24h, max 30 days) while automation rolls the new value into its environment.

## Create a key in Lodge

<VideoEmbed src="hNuqRQHw2YU" title="How to create an API key" caption="A short how-to video. The steps are written out here too." />

1. In Admin, open **API Keys** and select **New key**.
2. Name the key so you know later which one to revoke, then choose its project, the access it needs, such
   as **Read only** or **Agent operator**, and when it expires.
3. Select **Issue**. Copy the key now, because Lodge shows it only once, then select **I've saved it**.

## Why overlap

Hard cutoffs on a leaked credential are appropriate, but most rotations are routine: credential aging, policy-driven cycles, and suspected leaks where you want both halves to work briefly. The overlap window means:

- **The new key is live immediately.** The plaintext is returned exactly once at rotate time (same convention as POST `/api-keys`).
- **The old key keeps working** until `now + grace_hours`.
- **Automation rolls in its own time** — Kubernetes secret refresh, CI environment update, customer integration coordination — without a synchronized cutover.
- **Past the grace, the old key stops admitting traffic at the verify path** even before the cleanup sweep runs. The sweep just stamps `revoked_at` so listings drop the row.

For a tight cutoff (suspected active compromise), set `grace_hours=1`.

## Endpoint

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/api-keys/$KEY_ID/rotate \
  -H 'Content-Type: application/json' \
  -d '{"grace_hours": 24}'
```

Response:

```json
{
  "rotated_id": "uuid-of-the-old-key",
  "successor": {
    "id": "uuid-of-the-new-key",
    "name": "myname (rotated)",
    "key_prefix": "exk_aabb",
    "plaintext": "exk_<48 hex chars>",
    "scopes": [...],
    "...": "...full ApiKeyRead shape..."
  },
  "grace_until": "2026-05-03T01:00:00+00:00"
}
```

Capture `successor.plaintext` once — the server cannot display it again.

| Status | Meaning |
|---|---|
| **200** | Rotation succeeded |
| **404** | Key missing or already revoked |
| **409** | Key is already in a rotation chain — rotate the successor instead |
| **422** | `grace_hours` out of bounds (1..720) or other body validation failed |

The successor inherits everything from the rotated key:
- principal (user or service account)
- scopes
- rate limit
- expires_at

The successor's name has a `(rotated)` suffix so admin listings are visually distinct; operators can rename later via PATCH.

## Sweep

The verify path enforces the grace cutoff in real time, so a missed sweep can't leave a rotated key live past its grace window. The sweep is for the visible row's `revoked_at` stamp + audit emission:

```bash
curl -fsS -b cookies.txt -X POST <BASE>/api/api-keys/finalize-rotations
```

Response:

```json
{
  "finalized_count": 3,
  "finalized_ids": ["...", "...", "..."]
}
```

Wire this into a cron / Kubernetes CronJob (same shape as `revoke-idle`).

## Audit

Every rotation emits two `DomainEvent`s:

| Verb | When | Payload |
|---|---|---|
| `api_key.rotated` | At rotate time | rotated key id + successor id + grace cutoff |
| `api_key.rotation_finalized` | At sweep time | rotated key id + reason `rotation_grace_expired` |

The standard `api_key.revoked` event is NOT emitted on auto-finalization — the rotation-specific verb makes the post-mortem reasoning unambiguous when an admin asks "why did this key disappear?".

## Operator notes

- **Rotation chain.** Each `api_keys` row carries a `successor_id` pointer set at rotate time. Walking the chain reconstructs the full key history for a credential — useful for SOC2 evidence trails. The chain is read-only; rotation is one-way.
- **Already-rotated keys reject re-rotation with 409.** Rotate the successor instead. Aborting an in-flight rotation is a separate operation: revoke the rotated row directly via DELETE.
- **The grace window is per-rotation, not per-key.** A key rotated twice has two grace windows; each rotation creates a new chain link.
- **Keys created before rotation fields existed are unaffected** — they have `successor_id=NULL` and `rotation_grace_until=NULL`, and the verify path treats them as not-in-rotation.

## Where to read more

- `backend/modules/api_keys/service.py::rotate_api_key` + `finalize_expired_rotations`
- `backend/api/api_keys.py` — endpoints
- `backend/migrations/versions/0150_api_key_rotation.py` — schema
- `docs/auth/api-scopes.md` — scopes inheritance on rotation
