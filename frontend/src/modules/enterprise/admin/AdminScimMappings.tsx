import {
  IconAlertTriangle,
  IconLoader2,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { useAdminCan } from "@/hooks/useAdminAccess";
import { useAdminTenantTarget } from "@/hooks/useAdminTenantTarget";
import { useConfirm } from "@/providers/ConfirmProvider";
import { defineSourceText, useI18n, defineText } from "@/lib/i18n";

interface Mapping {
  id: string;
  tenant_id: string;
  idp_group_id: string;
  idp_group_display: string | null;
  lodge_group_id: string | null;
  grants_admin: boolean;
  created_at: string;
  updated_at: string;
}

interface IdpGroup {
  id: string;
  idp_group_id: string;
  display_name: string | null;
  member_user_ids: string[];
  last_seen_at: string;
}

interface DriftEntry {
  label: string;
  detail: string;
  idp_group_id: string | null;
  user_id: string | null;
}

interface DriftReport {
  unmapped_idp_groups: DriftEntry[];
  stale_mappings: DriftEntry[];
  role_mismatches: DriftEntry[];
  unprovisioned_members: DriftEntry[];
  truncated: boolean;
}

interface MappingForm {
  idp_group_id: string;
  idp_group_display: string;
  lodge_group_id: string;
  grants_admin: boolean;
}

const EMPTY_FORM: MappingForm = {
  idp_group_id: "",
  idp_group_display: "",
  lodge_group_id: "",
  grants_admin: false,
};

export function AdminScimMappings() {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const confirm = useConfirm();
  const [searchParams] = useSearchParams();
  const requestedTenantId = searchParams.get("tenant_id");
  const {
    tenants,
    tenantId,
    setTenantId,
    error: tenantsError,
  } = useAdminTenantTarget(requestedTenantId);
  // Reading takes tenant.settings.read (the route rule). A mapping decides
  // what access an identity-provider group confers, so writing one is
  // administrator-only on top of tenant.settings.write.
  const { can, systemAdmin, administrator } = useAdminCan();
  const canWrite =
    systemAdmin || (administrator && can("tenant.settings.write"));
  const [mappings, setMappings] = useState<Mapping[]>([]);
  const [idpGroups, setIdpGroups] = useState<IdpGroup[]>([]);
  const [drift, setDrift] = useState<DriftReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState<MappingForm>(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError(null);
    try {
      const [m, g, d] = await Promise.all([
        apiFetch<Mapping[]>("/admin/scim/group-role-mappings", {
          headers: { "X-Tenant-Id": tenantId },
        }),
        apiFetch<IdpGroup[]>("/admin/scim/idp-groups", {
          headers: { "X-Tenant-Id": tenantId },
        }),
        apiFetch<DriftReport>("/admin/scim/drift", {
          headers: { "X-Tenant-Id": tenantId },
        }),
      ]);
      setMappings(m ?? []);
      setIdpGroups(g ?? []);
      setDrift(d ?? null);
    } catch (e: unknown) {
      setError(
        e instanceof Error
          ? e.message
          : defineSourceText("Failed to load SCIM data"),
      );
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  useEffect(() => {
    if (tenantId) load();
  }, [tenantId, load]);

  function setField<K extends keyof MappingForm>(
    key: K,
    value: MappingForm[K],
  ) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  async function handleCreate() {
    if (!tenantId) return;
    if (!form.idp_group_id.trim()) {
      toast.error(i18nT("idp_group_id is required."));
      return;
    }
    setCreating(true);
    try {
      const body = {
        idp_group_id: form.idp_group_id.trim(),
        idp_group_display: form.idp_group_display.trim() || undefined,
        lodge_group_id: form.lodge_group_id.trim() || null,
        grants_admin: form.grants_admin,
      };
      await apiFetch("/admin/scim/group-role-mappings", {
        method: "POST",
        headers: { "X-Tenant-Id": tenantId },
        body: JSON.stringify(body),
      });
      setForm(EMPTY_FORM);
      await load();
      toast.success(i18nT("Mapping created"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Failed to create"));
    } finally {
      setCreating(false);
    }
  }

  async function handleToggleAdmin(mapping: Mapping) {
    if (!tenantId) return;
    try {
      await apiFetch(`/admin/scim/group-role-mappings/${mapping.id}`, {
        method: "PATCH",
        headers: { "X-Tenant-Id": tenantId },
        body: JSON.stringify({ grants_admin: !mapping.grants_admin }),
      });
      await load();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Toggle failed"));
    }
  }

  async function handleDelete(mapping: Mapping) {
    if (!tenantId) return;
    const confirmed = await confirm({
      title: i18nT("Delete mapping?"),
      description: defineText(
        'Removes the mapping for identity-provider group "{value0}". Existing role grants are NOT undone — flip them off first if needed.',
        { value0: mapping.idp_group_display || mapping.idp_group_id },
      ),
      confirmLabel: i18nT("Delete mapping"),
      variant: "destructive",
    });
    if (!confirmed) return;
    try {
      await apiFetch(`/admin/scim/group-role-mappings/${mapping.id}`, {
        method: "DELETE",
        headers: { "X-Tenant-Id": tenantId },
      });
      await load();
      toast.success(i18nT("Mapping deleted"));
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Delete failed"));
    }
  }

  if (!tenantId && !error && !tenantsError) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        {i18nT("No tenants found. Create a tenant first via the Tenants page.")}
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <div>
          <div className="text-lg font-semibold">
            {i18nT("SCIM role mapping")}
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            {i18nT(
              "Decide what Lodge access users receive from their identity-provider groups. The drift report shows mappings that need attention.",
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={load} disabled={loading}>
            {loading ? (
              <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
            ) : (
              <IconRefresh className="mr-1.5 h-4 w-4" />
            )}{" "}
            {i18nT("{value0} Refresh", { value0: " " })}
          </Button>
          {tenants.length > 1 && (
            <select
              className="rounded border border-border bg-background px-2 py-1.5 text-sm"
              value={tenantId}
              onChange={(e) => setTenantId(e.target.value)}
            >
              {tenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          )}
        </div>
      </div>

      {(error ?? tenantsError) && (
        <div className="rounded-lg bg-destructive/10 px-4 py-3 text-sm text-destructive">
          {error ?? tenantsError}
        </div>
      )}

      {canWrite && (
        <>
          <Separator />
          <h3 className="text-sm font-semibold">{i18nT("Add mapping")}</h3>
          <div className="space-y-3 rounded-lg border border-border p-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="mb-1 text-xs font-medium">
                  {i18nT("Identity-provider group ID")}
                </div>
                <Input
                  placeholder={i18nT("Identity-provider group ID")}
                  value={form.idp_group_id}
                  onChange={(e) => setField("idp_group_id", e.target.value)}
                  list="idp-group-options"
                />
                <datalist id="idp-group-options">
                  {idpGroups.map((g) => (
                    <option
                      key={g.id}
                      value={g.idp_group_id}
                      label={g.display_name ?? g.idp_group_id}
                    />
                  ))}
                </datalist>
              </div>
              <div>
                <div className="mb-1 text-xs font-medium">
                  {i18nT("Display name (optional)")}
                </div>
                <Input
                  placeholder={i18nT("e.g. Engineering Admins")}
                  value={form.idp_group_display}
                  onChange={(e) =>
                    setField("idp_group_display", e.target.value)
                  }
                />
              </div>
            </div>
            <div>
              <div className="mb-1 text-xs font-medium">
                {i18nT("Lodge group ID (optional)")}
              </div>
              <Input
                placeholder={i18nT("Paste from Groups")}
                value={form.lodge_group_id}
                onChange={(e) => setField("lodge_group_id", e.target.value)}
              />
              <p className="mt-1 text-xs text-muted-foreground">
                {i18nT(
                  "When set, members of the identity-provider group inherit this Lodge group's project access.",
                )}
              </p>
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="h-4 w-4 rounded border-border"
                checked={form.grants_admin}
                onChange={(e) => setField("grants_admin", e.target.checked)}
              />
              <span>{i18nT("Grant tenant admin to every member")}</span>
            </label>
            <div className="flex justify-end">
              <Button onClick={handleCreate} disabled={creating || loading}>
                {creating ? (
                  <IconLoader2 className="mr-1.5 h-4 w-4 animate-spin" />
                ) : (
                  <IconPlus className="mr-1.5 h-4 w-4" />
                )}{" "}
                {i18nT("{value0} Add mapping", { value0: " " })}
              </Button>
            </div>
          </div>
        </>
      )}

      <Separator />
      <h3 className="text-sm font-semibold">{i18nT("Existing mappings")}</h3>
      {mappings.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {i18nT("No mappings configured.")}
        </p>
      ) : (
        <div className="space-y-2">
          {mappings.map((m) => (
            <div
              key={m.id}
              className="flex items-center justify-between rounded-lg border border-border px-4 py-3 text-sm"
            >
              <div className="min-w-0">
                <div className="font-medium">
                  {m.idp_group_display || m.idp_group_id}
                </div>
                <div className="text-xs text-muted-foreground">
                  {i18nRich("Provider group:<tag0>{value0}</tag0>", {
                    value0: m.idp_group_id,
                    tag0: (chunks) => <code>{chunks}</code>,
                  })}
                  {m.lodge_group_id && (
                    <>
                      {" · "}
                      {i18nT("Lodge group:")}
                      <code>{m.lodge_group_id}</code>
                    </>
                  )}
                </div>
              </div>
              {canWrite ? (
                <div className="flex items-center gap-2">
                  <label className="flex items-center gap-1.5 text-xs">
                    <input
                      type="checkbox"
                      className="h-4 w-4 rounded border-border"
                      checked={m.grants_admin}
                      onChange={() => handleToggleAdmin(m)}
                    />
                    {i18nRich("grants admin")}
                  </label>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="text-destructive hover:text-destructive"
                    onClick={() => handleDelete(m)}
                  >
                    <IconTrash className="h-4 w-4" />
                  </Button>
                </div>
              ) : (
                m.grants_admin && (
                  <span className="text-xs text-muted-foreground">
                    {i18nRich("grants admin")}
                  </span>
                )
              )}
            </div>
          ))}
        </div>
      )}

      <Separator />
      <h3 className="flex items-center gap-2 text-sm font-semibold">
        <IconAlertTriangle className="h-4 w-4" />
        {i18nT("Drift report")}
      </h3>
      {drift === null ? (
        <p className="text-sm text-muted-foreground">
          {i18nT("No drift data yet.")}
        </p>
      ) : (
        <div className="space-y-4">
          {drift.truncated && (
            <div className="rounded-lg bg-yellow-500/10 px-4 py-3 text-sm text-yellow-700 dark:text-yellow-400">
              {i18nT(
                "Some sections are capped at 500 rows. Narrow the identity-provider push at the source for a complete picture.",
              )}
            </div>
          )}
          {(
            [
              [
                i18nT("Unmapped identity-provider groups"),
                drift.unmapped_idp_groups,
              ],
              [i18nT("Stale mappings"), drift.stale_mappings],
              [i18nT("Role mismatches"), drift.role_mismatches],
              [i18nT("Unprovisioned members"), drift.unprovisioned_members],
            ] as const
          ).map(([title, entries]) => (
            <div key={title} className="rounded-lg border border-border">
              <div className="border-b border-border bg-muted/30 px-4 py-2 text-xs font-semibold">
                {title} ({entries.length})
              </div>
              {entries.length === 0 ? (
                <div className="px-4 py-3 text-xs text-muted-foreground">
                  {i18nT("None — this bucket is clean.")}
                </div>
              ) : (
                <ul className="divide-y divide-border">
                  {entries.slice(0, 50).map((entry, idx) => (
                    <li key={`${title}-${idx}`} className="px-4 py-2.5 text-xs">
                      <div className="font-medium">{entry.label}</div>
                      <div className="text-muted-foreground">
                        {entry.detail}
                      </div>
                    </li>
                  ))}
                  {entries.length > 50 && (
                    <li className="px-4 py-2.5 text-xs text-muted-foreground">
                      {i18nRich("…and {value0} more (showing first 50).", {
                        value0: entries.length - 50,
                      })}
                    </li>
                  )}
                </ul>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
