import { IconAlertTriangle } from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { Group } from "./AdminGroups";

/**
 * Groups created before groups required an organization. They cannot be
 * granted any project until they are placed in one.
 */
export function UnassignedGroups({
  groups,
  tenantId,
  tenantName,
  onMoved,
  onError,
}: {
  groups: Group[];
  tenantId: string;
  tenantName: string;
  onMoved: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const { t } = useI18n();
  const [busy, setBusy] = useState<string | null>(null);

  const move = async (group: Group) => {
    setBusy(group.id);
    try {
      await apiFetch(`/groups/${encodeURIComponent(group.id)}/tenant`, {
        method: "PUT",
        body: JSON.stringify({ tenant_id: tenantId }),
      });
      await onMoved();
      toast.success(
        t("Moved {value0} to {value1}", {
          value0: group.name,
          value1: tenantName,
        }),
      );
    } catch (cause) {
      onError(
        cause instanceof Error
          ? cause.message
          : defineSourceText("Move failed"),
      );
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="mx-3 mt-3 rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs">
      <div className="flex items-center gap-2 font-medium">
        <IconAlertTriangle size={14} />
        {t(
          "These groups have no organization, so they cannot be given project access.",
        )}
      </div>
      <ul className="mt-2 space-y-1">
        {groups.map((group) => (
          <li key={group.id} className="flex items-center gap-2">
            <span className="min-w-0 flex-1 truncate">{group.name}</span>
            <Button
              size="xs"
              variant="outline"
              disabled={busy !== null}
              onClick={() => void move(group)}
            >
              {busy === group.id
                ? t("Moving…")
                : t("Move to {value0}", { value0: tenantName })}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}
