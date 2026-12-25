import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { useI18n } from "@/lib/i18n";

/** Mirrors backend/api/groups/schemas.py:GroupOut, only the fields rendered. */
interface GroupOption {
  id: string;
  tenant_id: string | null;
  name: string;
  member_count: number;
  project_grant_count: number;
}

export function InviteGroups({
  tenantId,
  selected,
  onChange,
}: {
  tenantId: string | null;
  selected: string[];
  onChange: (selected: string[]) => void;
}) {
  const { t } = useI18n();
  const [groups, setGroups] = useState<GroupOption[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    // A system admin has no home tenant; ask for the invitee's tenant so its
    // groups are listed. Tenant-bound admins always get their own tenant.
    apiFetch<GroupOption[]>("/groups", {
      signal: controller.signal,
      headers: tenantId ? { "X-Tenant-Id": tenantId } : undefined,
    })
      .then((result) => setGroups(result))
      .catch((err) => {
        if (!controller.signal.aborted)
          setError(
            err instanceof Error ? err.message : t("Failed to load groups"),
          );
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [t, tenantId]);

  const available = groups.filter((group) => group.tenant_id === tenantId);

  return (
    <fieldset className="flex min-w-0 flex-col gap-1 text-xs font-medium">
      <legend>{t("Groups")}</legend>
      <p className="font-normal text-muted-foreground">
        {t(
          "Members get every project role granted to the group. Removing someone from the group removes that access.",
        )}
      </p>
      {loading ? <p role="status">{t("Loading groups...")}</p> : null}
      {error ? (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      ) : null}
      {!loading && !error && available.length === 0 ? (
        <p className="font-normal text-muted-foreground">
          {t(
            "No groups in this organization yet. Create one under Admin, Groups.",
          )}
        </p>
      ) : null}
      <div className="max-h-40 overflow-y-auto">
        {available.map((group) => (
          <label
            key={group.id}
            className="flex min-w-0 items-center gap-2 py-1"
          >
            <input
              type="checkbox"
              checked={selected.includes(group.id)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...selected, group.id]
                    : selected.filter((id) => id !== group.id),
                )
              }
            />
            <span className="min-w-0 flex-1 truncate">{group.name}</span>
            <span className="font-normal text-muted-foreground">
              {t("{count, plural, one {# project} other {# projects}}", {
                count: group.project_grant_count,
              })}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
