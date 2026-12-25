# SCIM Group-to-Role Mapping & Drift Report

Lodge's SCIM surface supports IdP-pushed **Groups** as well as Users. Operators can map IdP groups to Lodge roles in the admin UI, and a four-bucket drift report surfaces what's out of sync between IdP state and Lodge state.

## Why mapping?

SCIM by itself does **not** assign roles. The IdP says "user X is a member of IdP group Y"; Lodge has to decide whether that means user X gets `is_admin=True`, gets added to a Lodge `Group` for project-role grants, or gets nothing.

Mapping is operator-managed because the IdP's group catalog is the customer's source of truth, while Lodge owns the application role surface. Only the operator knows which IdP group means "tenant admin" in this Lodge install.

## Endpoints

### SCIM (token-authed)

- `POST /scim/v2/Groups` — IdP pushes a Group. Caches the snapshot in `scim_idp_groups` and applies any matching mapping's grants.
- `PATCH /scim/v2/Groups/{id}` — IdP updates members. Re-runs the mapping evaluator on the new member list.
- `DELETE /scim/v2/Groups/{id}` — IdP deletes the Group. Removes the snapshot but **preserves** the matching mapping (it shows up in the drift report so the operator decides whether to clean it up).
- `GET /scim/v2/Groups` — list snapshot rows (filterable by `displayName eq "..."`).

### Admin (cookie-authed)

- `GET /api/admin/scim/group-role-mappings` — list mappings for the tenant in `X-Tenant-Id`.
- `POST /api/admin/scim/group-role-mappings` — create a mapping.
- `PATCH /api/admin/scim/group-role-mappings/{id}` — update a mapping.
- `DELETE /api/admin/scim/group-role-mappings/{id}` — delete a mapping.
- `GET /api/admin/scim/idp-groups` — list cached IdP-group snapshots for the picker (limit ≤ 500).
- `GET /api/admin/scim/drift?stale_days=N` — four-bucket drift report (default `stale_days=7`).

## Mapping shape

```json
{
  "idp_group_id": "okta-id-0001",
  "idp_group_display": "Engineering Admins",
  "lodge_group_id": "uuid-of-an-existing-lodge-group | null",
  "grants_admin": true
}
```

Either or both of `lodge_group_id` and `grants_admin` can apply:

- **`grants_admin=true`** flips `User.is_admin` on every member of the IdP group. The operator should pair this with a small, tightly-controlled IdP group — a misconfigured Okta dynamic-rule that puts every employee in "engineering" would then make every employee a Lodge admin.
- **`lodge_group_id`** (when set) attaches every member to the named Lodge `Group`. The Lodge group's existing `ProjectGroupMember` rows then carry the per-project role grants. The Lodge group's `external_id` is auto-stamped to the IdP group id on the first push so subsequent renames in the IdP don't lose the binding.
- A mapping with neither set is a no-op (operator records the IdP group exists but doesn't grant anything yet — useful for staging).

Cross-tenant probes are guarded: a `lodge_group_id` that points at a Group in a different tenant is rejected with **422**, and a `mapping_id` PATCH/DELETE that references a mapping in another tenant returns **404** (not 403 — we don't leak existence).

## Drift report

```bash
curl -fsS -b cookies.txt -H "X-Tenant-Id: $TENANT_ID" \
  '<BASE>/api/admin/scim/drift?stale_days=7' \
  | python3 -m json.tool
```

Four buckets, each capped at 500 rows server-side (`truncated=true` when any bucket hit the cap — narrow scope at the IdP source rather than asking the report to grow unbounded):

| Bucket | What it means | Action |
|---|---|---|
| `unmapped_idp_groups` | IdP pushed this Group but no Lodge mapping exists | Create a mapping or document the intentional skip |
| `stale_mappings` | Mapping exists but the IdP hasn't pushed it within `stale_days` | Verify the mapping is still relevant; the IdP may have renamed/removed the group |
| `role_mismatches` | A user's `is_admin` state doesn't match what their IdP membership would imply | Flip the user's role manually or fix the mapping configuration |
| `unprovisioned_members` | An IdP-group member doesn't yet exist as a Lodge user | Push the User via SCIM (or wait for the IdP's next sync) |

### Last-admin guard

The mapping evaluator **refuses** to demote a user via `revoke_admin_if_safe` when doing so would leave the tenant with zero admins. This protects against an IdP misconfiguration that drops the admin group from the user's claim and would otherwise lock the operator out. Skipped demotions don't surface as errors — they show up as `role_mismatches` entries in the drift report so the operator notices and can address the root cause.

## Cross-tenant safety notes

- The SCIM bearer token in `LODGE_SCIM_AUTH_TOKEN` is currently **single-tenant** — one token per Lodge install. A multi-tenant SaaS deployment that needs separate tokens per tenant should issue distinct Lodge installs (one per customer subdomain) until per-tenant SCIM tokens are wired up.
- `idp_group_id` is the join key, never `displayName`. IdPs rename groups; ids are forever.
- `member_user_ids` in the snapshot is a JSONB array of Lodge UUIDs — the SCIM endpoint resolves IdP-side member references against `User` rows at push time and silently drops members it can't resolve. Those silent drops show up in `unprovisioned_members` so the operator notices.

## Where to read more

- `backend/core/scim/groups.py` — Group resource translation + mapping evaluator + last-admin guard.
- `backend/core/scim/mappings.py` — mapping CRUD + drift report computation.
- `backend/enterprise/api/admin_scim.py` — admin endpoints.
- `backend/enterprise/api/scim.py::list_groups` and below — SCIM Group endpoints.
- `docs/auth/scim.md` — IdP-side configuration walkthrough (Okta, Azure AD, Google Workspace).
