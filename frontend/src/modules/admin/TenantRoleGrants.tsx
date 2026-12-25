import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/lib/i18n";
import {
  isTenantAdminRole,
  type PrincipalOption,
  type RoleDefinition,
} from "./accessControlTypes";
import { accessControlRequest } from "./accessControlApi";
import { dataTable } from "@/components/ui/data-list";
import { fieldClass } from "@/components/ui/field";
import { Pill } from "@/components/ui/pill";
import { RowRemoveAction } from "@/components/ui/row-actions";
import { Section } from "@/components/ui/section";

interface Grant {
  id: string;
  user_id: string | null;
  group_id: string | null;
}

export function TenantRoleGrants({
  role,
  principals,
  tenantId,
  canManage,
}: {
  role: RoleDefinition | null;
  principals: PrincipalOption[];
  tenantId: string | null;
  /** tenant.user.manage: grant and revoke. Listing needs only read. */
  canManage: boolean;
}) {
  const { t: i18nT } = useI18n();
  const [grants, setGrants] = useState<Grant[]>([]);
  const [principalKey, setPrincipalKey] = useState("");

  const load = useCallback(async () => {
    if (!role || role.scope !== "tenant") {
      setGrants([]);
      return;
    }
    try {
      const response = await apiFetch<{ grants: Grant[] }>(
        `/admin/roles/${role.id}/grants`,
        accessControlRequest(tenantId),
      );
      setGrants(response.grants);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Role grants failed"),
      );
    }
  }, [i18nT, role, tenantId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!role || role.scope !== "tenant") return null;
  // Holders of the built-in administrator role are listed, never edited here.
  const followsAdminSetting = isTenantAdminRole(role);
  const editable = canManage && !followsAdminSetting;

  const principal = principals.find(
    (item) => `${item.kind}:${item.id}` === principalKey,
  );
  const labelFor = (grant: Grant) =>
    principals.find((item) => item.id === (grant.user_id ?? grant.group_id))
      ?.label ??
    grant.user_id ??
    grant.group_id ??
    i18nT("Unknown");

  const grantRole = async () => {
    if (!principal) return;
    try {
      await apiFetch(
        `/admin/roles/${role.id}/grants`,
        accessControlRequest(tenantId, {
          method: "POST",
          body: JSON.stringify({ [`${principal.kind}_id`]: principal.id }),
        }),
      );
      await load();
      toast.success(i18nT("Role granted"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Role grant failed"),
      );
    }
  };

  const revoke = async (grant: Grant) => {
    const key = grant.user_id ? "user_id" : "group_id";
    const id = grant.user_id ?? grant.group_id;
    try {
      await apiFetch(
        `/admin/roles/${role.id}/grants?${key}=${encodeURIComponent(id ?? "")}`,
        accessControlRequest(tenantId, { method: "DELETE" }),
      );
      await load();
      toast.success(i18nT("Role revoked"));
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : i18nT("Role revoke failed"),
      );
    }
  };

  return (
    <Section
      flush
      title={i18nT("Tenant-wide grants")}
      description={
        followsAdminSetting
          ? i18nT(
              "Everyone marked as an administrator on the Users page holds this role. Change it there.",
            )
          : i18nT("People and groups who hold this role in every project.")
      }
      actions={<Pill>{grants.length}</Pill>}
    >
      {grants.length === 0 ? (
        <p className="px-4 py-6 text-center text-xs text-muted-foreground">
          {i18nT("Nobody holds this role yet.")}
        </p>
      ) : (
        <div className="max-h-64 overflow-y-auto">
          <table className={dataTable.root}>
            <tbody>
              {grants.map((grant) => (
                <tr key={grant.id} className={dataTable.row}>
                  <td className={dataTable.td}>{labelFor(grant)}</td>
                  <td className={`${dataTable.td} w-10 text-right`}>
                    {editable && (
                      <RowRemoveAction
                        label={i18nT("Revoke {name}", {
                          name: labelFor(grant),
                        })}
                        onClick={() => void revoke(grant)}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editable && (
        <div className="flex items-center gap-2 border-t bg-surface-sunken px-4 py-3">
          <select
            className={`${fieldClass} flex-1`}
            aria-label={i18nT("Person or group to grant")}
            value={principalKey}
            onChange={(event) => setPrincipalKey(event.target.value)}
          >
            <option value="">{i18nT("Choose person or group")}</option>
            {principals.map((item) => (
              <option
                key={`${item.kind}:${item.id}`}
                value={`${item.kind}:${item.id}`}
              >
                {item.label} ({item.kind})
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="outline"
            disabled={!principal}
            onClick={() => void grantRole()}
          >
            {i18nT("Grant")}
          </Button>
        </div>
      )}
    </Section>
  );
}
