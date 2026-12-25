import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  snapshotName,
  type EntityResolutionDecision,
} from "../entityResolutionTypes";
import { defineSourceText, defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import type { I18nContextValue } from "@/lib/i18n";

type ConfirmRepair = (options: {
  title: LocalizedText;
  description: LocalizedText;
  confirmLabel: LocalizedText;
}) => Promise<boolean>;

export async function repairResolutionDecision({
  decision,
  confirm,
  setActionId,
  reload,
  translate,
}: {
  decision: EntityResolutionDecision;
  confirm: ConfirmRepair;
  setActionId: (decisionId: string | null) => void;
  reload: () => Promise<void>;
  translate: I18nContextValue["t"];
}) {
  const sourceName = snapshotName(decision.source_entity_snapshot);
  const candidateName = snapshotName(decision.candidate_entity_snapshot);
  const accepted = await confirm({
    title: defineText('Separate "{value0}" and "{value1}"?', {
      value0: sourceName,
      value1: candidateName,
    }),
    description: defineText(
      "This marks the model decision as corrected and rebuilds the active entity graph without that merge. Other accepted decisions remain applied.",
    ),
    confirmLabel: defineText("Repair merge"),
  });
  if (!accepted) return;
  setActionId(decision.id);
  try {
    await apiFetch(`/admin/entity-resolution-decisions/${decision.id}/repair`, {
      method: "POST",
      body: JSON.stringify({
        note: defineSourceText("Operator separated {value0} from {value1}.", { value0: sourceName, value1: candidateName }),
      }),
    });
    toast.success(translate("Repair queued"));
    await reload();
  } catch (error) {
    toast.error(
      error instanceof Error
        ? error.message
        : translate("Failed to repair merge"),
    );
  } finally {
    setActionId(null);
  }
}
