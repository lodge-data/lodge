import { useLocation, useNavigate } from "react-router-dom";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { DocumentBodyCard } from "@/modules/lineage/DocumentBodyCard";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { usePickMode } from "@/modules/lineage/usePickMode";

/** Citation links and location picking open the reader explicitly. */
export function DocumentInfoCitationReader({
  projectId,
  documentId,
}: {
  projectId: string | undefined;
  documentId: string | undefined;
}) {
  const { t } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const target = useLocatorTarget("document");
  const pick = usePickMode("document", documentId);
  if (!projectId || !documentId || (!target && !pick)) return null;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (open) return;
        if (pick) pick.cancel();
        else
          navigate(`${location.pathname}${location.search}`, { replace: true });
      }}
    >
      <DialogContent
        className="max-h-[85vh] overflow-auto sm:max-w-4xl"
        aria-describedby={undefined}
      >
        <DialogHeader>
          <DialogTitle>{t("Document text")}</DialogTitle>
        </DialogHeader>
        <DocumentBodyCard projectId={projectId} documentId={documentId} />
      </DialogContent>
    </Dialog>
  );
}
