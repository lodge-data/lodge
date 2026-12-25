import { IconUsersGroup } from "@tabler/icons-react";
import { useState } from "react";
import { ShellTooltip } from "@/components/layout/ShellSplitLayout";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useI18n } from "@/lib/i18n";
import { AssetSharingEditor } from "./AssetSharingEditor";
import { sharingPath } from "./assetSharingApi";

export function AssetSharingButton({
  projectId,
  kind,
  assetId,
}: {
  projectId: string;
  kind: string;
  assetId: string;
}) {
  const { t: i18nT } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <>
      <ShellTooltip label={i18nT("Sharing")}>
        <Button
          size="icon-sm"
          variant="outline"
          aria-label={i18nT("Sharing")}
          onClick={() => setOpen(true)}
        >
          <IconUsersGroup />
        </Button>
      </ShellTooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>{i18nT("Sharing")}</DialogTitle>
          </DialogHeader>
          {open && (
            <AssetSharingEditor base={sharingPath(projectId, kind, assetId)} />
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
