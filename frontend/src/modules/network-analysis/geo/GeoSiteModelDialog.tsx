import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { GeoSiteModel } from "./useGeoSiteModels";
import { SiteModelCanvas } from "../spatial/SiteModelCanvas";
import { useI18n } from "@/lib/i18n";

export interface GeoSiteModelPreview {
  model: GeoSiteModel;
  longitude: number;
  latitude: number;
}

interface GeoSiteModelDialogProps {
  preview: GeoSiteModelPreview | null;
  onClose: () => void;
}

/** Isolated orbit viewer for an entity-attached glTF model. */
export function GeoSiteModelDialog({
  preview,
  onClose,
}: GeoSiteModelDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const closeViewer = () => {
    onClose();
  };

  return (
    <Dialog
      open={preview !== null}
      onOpenChange={(open) => !open && closeViewer()}
    >
      <DialogContent className="grid max-h-[calc(100vh-2rem)] grid-rows-[auto_minmax(0,1fr)_auto] gap-0 overflow-hidden rounded-sm p-0 sm:max-w-5xl">
        <DialogHeader className="border-b border-border px-4 py-3 pr-12">
          <DialogTitle className="truncate text-sm">
            {preview?.model.name ?? i18nT("3D data")}
          </DialogTitle>
          <DialogDescription className="text-xs">
            {i18nT(
              "Orbit, pan, and zoom the validated model attached to this object.",
            )}
          </DialogDescription>
        </DialogHeader>
        <div className="relative h-[min(68vh,46rem)] min-h-80 overflow-hidden bg-[#090c12]">
          <SiteModelCanvas model={preview?.model ?? null} />
          <div className="pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/70 to-transparent px-4 pb-3 pt-10 text-caption text-slate-300">
            {i18nT("Drag to orbit · Shift-drag to pan · Scroll to zoom")}
          </div>
        </div>
        <div className="flex min-w-0 items-center justify-between gap-3 border-t border-border px-4 py-2 text-caption text-muted-foreground">
          {i18nRich("<tag0>Version {value0}</tag0>", {
            value0: preview?.model.version,
            tag0: (chunks) => <span className="truncate">{chunks}</span>,
          })}
          {preview?.model.copyright ? (
            <span className="truncate text-right">
              {preview.model.copyright}
            </span>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
