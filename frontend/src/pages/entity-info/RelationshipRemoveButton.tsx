import { IconTrash } from "@tabler/icons-react";
import { useState } from "react";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import { LightweightTooltip } from "@/components/ui/lightweight-tooltip";
import { defineSourceText, defineText, useI18n } from "@/lib/i18n";
import { showErrorToast, showSuccessToast } from "@/lib/toastBus";
import { linkErrorMessage } from "@/modules/asset-info/linkRecordModel";
import { useConfirm } from "@/providers/ConfirmProvider";

/** Removes a link a person added by hand. Links a pipeline wrote stay put. */
export function RelationshipRemoveButton({
  projectId,
  relationshipId,
  linkLabel,
  otherName,
  onRemoved,
}: {
  projectId: string;
  relationshipId: string;
  linkLabel: string;
  otherName: string;
  onRemoved: () => void | Promise<void>;
}) {
  const { t: i18nT } = useI18n();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);

  async function remove() {
    const approved = await confirm({
      title: defineText('Remove the "{link}" link to {other}?', {
        link: linkLabel,
        other: otherName,
      }),
      description: defineText(
        "Both records stay. The audit history keeps a record of the removed link.",
      ),
      confirmLabel: defineText("Remove link"),
      variant: "destructive",
    });
    if (!approved) return;
    setBusy(true);
    try {
      await apiFetch(
        `/ontology/relationships/${encodeURIComponent(relationshipId)}?project_id=${encodeURIComponent(projectId)}`,
        { method: "DELETE" },
      );
      showSuccessToast(i18nT("Link removed"));
      await onRemoved();
    } catch (error) {
      showErrorToast(linkErrorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <LightweightTooltip label={defineSourceText("Remove this link")}>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        disabled={busy}
        aria-label={i18nT("Remove this link")}
        onClick={() => void remove()}
      >
        <IconTrash className="size-3.5" aria-hidden />
      </Button>
    </LightweightTooltip>
  );
}
