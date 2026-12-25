import {
  IconAlertTriangle,
  IconCheck,
  IconLoader2,
  IconRestore,
} from "@tabler/icons-react";
import { useState } from "react";
import { toast } from "sonner";

import { apiFetch } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { useConfirm } from "@/providers/ConfirmProvider";

import { ADMIN_ASSET_KIND_OPTIONS, assetKindLabel } from "../adminAssetKinds";
import { AssetKindSelect } from "../adminAssetKindControls";
import { extractUuid } from "./helpers";
import type { AssetLookupResponse, AssetRestoreResponse } from "./types";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";

export function AssetRestoreDialog({
  filename,
  onClose,
}: {
  filename: string;
  onClose: () => void;
}) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const [kind, setKind] = useState<string>(ADMIN_ASSET_KIND_OPTIONS[0]);
  const [assetRef, setAssetRef] = useState("");
  const [lookupResult, setLookupResult] = useState<AssetLookupResponse | null>(
    null,
  );
  const [checking, setChecking] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const confirm = useConfirm();

  const checkAsset = async () => {
    const id = extractUuid(assetRef);
    if (!id) {
      toast.error(i18nT("Paste an asset URL or UUID"));
      return;
    }
    setChecking(true);
    setLookupResult(null);
    try {
      const result = await apiFetch<AssetLookupResponse>(
        `/admin/backups/${encodeURIComponent(filename)}/assets/${kind}/${encodeURIComponent(id)}`,
      );
      setLookupResult(result);
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Lookup failed"));
    } finally {
      setChecking(false);
    }
  };

  const restoreAsset = async () => {
    const id = extractUuid(assetRef);
    if (!id) {
      toast.error(i18nT("Paste an asset URL or UUID"));
      return;
    }
    const ok = await confirm({
      title: i18nT("Restore this asset?"),
      description: defineText(
        "This will overwrite the live {value0} row {value1} with the version from {value2}. The operation runs while the API is live and emits an audit event.",
        { value0: assetKindLabel(kind), value1: id, value2: filename },
      ),
      confirmLabel: i18nT("Restore"),
    });
    if (!ok) return;
    setRestoring(true);
    try {
      const result = await apiFetch<AssetRestoreResponse>(
        `/admin/backups/${encodeURIComponent(filename)}/assets/${kind}/${encodeURIComponent(id)}/restore`,
        { method: "POST" },
      );
      if (result.restored) {
        toast.success(
          i18nT("Restored {value0} {value1} from {value2}", {
            value0: kind,
            value1: id,
            value2: filename,
          }),
        );
        onClose();
      } else {
        toast.error(i18nT("Asset not found in backup — nothing was restored."));
      }
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : i18nT("Restore failed"));
    } finally {
      setRestoring(false);
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !restoring) onClose();
      }}
    >
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <IconRestore
              className="h-5 w-5 text-muted-foreground"
              aria-hidden
            />
            {i18nT("Restore asset from backup")}
          </DialogTitle>
          <DialogDescription>
            {i18nT("Extracts a single asset row from {value0}", {
              value0: " ",
            })}
            <code className="rounded bg-muted px-1 text-caption">
              {filename}
            </code>
            {i18nT(
              "{value0} and upserts it into the live database. The API stays running.",
              { value0: " " },
            )}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div>
            <div className="mb-1 text-xs font-medium">
              {i18nT("Asset kind")}
            </div>
            <AssetKindSelect
              id="backup-restore-kind"
              value={kind}
              onChange={(next) => {
                setKind(next);
                setLookupResult(null);
              }}
            />
          </div>
          <div>
            <div className="mb-1 text-xs font-medium">
              {i18nT("Asset URL or ID")}
            </div>
            <Input
              placeholder="/projects/.../documents/550e8400-e29b-41d4-a716-446655440000"
              value={assetRef}
              onChange={(e) => {
                setAssetRef(e.target.value);
                setLookupResult(null);
              }}
              className="font-mono text-xs"
            />
            {extractUuid(assetRef) ? (
              <div className="mt-1 text-caption text-muted-foreground">
                {i18nRich("Parsed ID: <tag0> {value0} </tag0>", {
                  value0: extractUuid(assetRef),
                  tag0: (chunks) => (
                    <code className="rounded bg-muted px-1">{chunks}</code>
                  ),
                })}
              </div>
            ) : null}
          </div>

          <Button
            size="sm"
            variant="outline"
            onClick={checkAsset}
            disabled={checking || !extractUuid(assetRef)}
            className="w-full"
          >
            {checking ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : null}{" "}
            {i18nT("{value0} Check backup", { value0: " " })}
          </Button>

          {lookupResult && (
            <div
              className={`rounded-lg border px-3 py-2.5 text-xs ${
                lookupResult.found
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-400"
              }`}
            >
              {lookupResult.found ? (
                <div className="flex items-center gap-1.5">
                  <IconCheck className="h-3.5 w-3.5" />
                  {i18nRich("Found in backup — table <tag0> {value0} </tag0>", {
                    value0: lookupResult.table_name,
                    tag0: (chunks) => (
                      <code className="rounded bg-muted px-1">{chunks}</code>
                    ),
                  })}
                </div>
              ) : (
                <div className="flex items-center gap-1.5">
                  <IconAlertTriangle className="h-3.5 w-3.5" />
                  {i18nRich("Not found in this backup file")}
                </div>
              )}
            </div>
          )}
        </div>

        <DialogFooter>
          <Button
            size="sm"
            variant="outline"
            onClick={onClose}
            disabled={restoring}
          >
            {i18nT("Cancel")}
          </Button>
          <Button
            size="sm"
            onClick={restoreAsset}
            disabled={restoring || !lookupResult?.found}
          >
            {restoring ? (
              <IconLoader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
            ) : (
              <IconRestore className="mr-1.5 h-3.5 w-3.5" />
            )}{" "}
            {i18nT("{value0} Restore asset", { value0: " " })}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
