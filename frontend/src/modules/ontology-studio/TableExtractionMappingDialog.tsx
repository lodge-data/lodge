import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import { TabularOntologyMappingPanel } from "@/modules/tabular-ontology/TabularOntologyMappingPanel";

export function TableExtractionMappingDialog({
  projectId,
  target,
  startNew = true,
  onClose,
  onActivated,
}: {
  projectId: string;
  target: CompletenessAsset | null;
  /** Open on a new mapping draft rather than the table's mapping list. */
  startNew?: boolean;
  onClose: () => void;
  onActivated: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <Dialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{i18nT("Table extraction")}</DialogTitle>
          <DialogDescription>
            {i18nT(
              "Map table rows into items, then materialize them as a monitored extraction run.",
            )}
          </DialogDescription>
        </DialogHeader>
        {target ? (
          <TabularOntologyMappingPanel
            key={target.asset_id}
            projectId={projectId}
            datatableId={target.asset_id}
            datatableName={target.name}
            startNew={startNew}
            onMappingActivated={onActivated}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
