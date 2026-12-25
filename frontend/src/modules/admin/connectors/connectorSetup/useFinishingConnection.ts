import { useState } from "react";
import type { AddConnectorDialogProps } from "./types";
import type { AdminConnector } from "@/api/types";

/** A just-created connection whose provider must still be told about Lodge
 *  (reply URLs and the like) gets a last screen that finishes it. The caller
 *  hears about the new connection only when that screen closes, so a caller
 *  that closes the dialog on creation cannot skip it. */
export function useFinishingConnection(
  onCreated: AddConnectorDialogProps["onCreated"],
  onClose: AddConnectorDialogProps["onClose"],
) {
  const [finishing, setFinishing] = useState<AdminConnector | null>(null);
  const completeFinishing = async () => {
    if (finishing) await onCreated(finishing);
    onClose();
  };
  return {
    startFinishing: setFinishing,
    finishingConnectorId: finishing?.id ?? null,
    completeFinishing,
  };
}
