import { useEditorSession } from "@/hooks/useEditorSession";
import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  fetchCitationEdgeTypes,
  patchCitation,
  type Citation,
  type CitationUpdate,
} from "@/modules/lineage/api";
import {
  citationSides,
  type CitationAttachedAsset,
} from "@/modules/lineage/citationLinks";
import { emitCitationChanged } from "@/modules/lineage/citationEvents";
import { citationLocatorFormatter } from "@/modules/lineage/citationSurfaces";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { formatAssetLabel } from "@/modules/workspace/format";
import { showSuccessToast } from "@/lib/toastBus";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface CitationEditDialogProps {
  citation: Citation;
  attachedAsset?: CitationAttachedAsset;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function CitationEditDialog({
  citation,
  attachedAsset,
  open,
  onOpenChange,
}: CitationEditDialogProps) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const { projectId } = useParams<{ projectId: string }>();
  const sides = useMemo(
    () => citationSides(citation, attachedAsset),
    [citation, attachedAsset],
  );
  const sourceAsset = sides.sourceAsset;
  const sourceMeta = sourceAsset ? getAssetKindMeta(sourceAsset.kind) : null;
  const sourceEditable = Boolean(
    citation.direction === "incoming" && citation.accessible && sourceAsset,
  );
  const [target, setTarget] = useState<AssetPickerValue | null>(null);
  const [edgeType, setEdgeType] = useState(citation.edge_type);
  const [edgeTypeOptions, setEdgeTypeOptions] = useState<string[] | null>(null);
  const [clearSourceLocation, setClearSourceLocation] = useState(false);
  const [clearCitingLocation, setClearCitingLocation] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEditorSession(open, JSON.stringify([projectId, citation.edge_id]), () => {
    setEdgeType(citation.edge_type);
    setClearSourceLocation(false);
    setClearCitingLocation(false);
    setError(null);
    setTarget(
      sourceEditable && sourceAsset && sourceMeta
        ? {
            id: sourceAsset.id,
            kind: sourceAsset.kind,
            name: formatAssetLabel(
              citation.other_name,
              sourceAsset.kind,
              sourceAsset.id,
            ),
          }
        : null,
    );
  });

  useEffect(() => {
    if (!open || edgeTypeOptions !== null) return;
    let cancelled = false;
    fetchCitationEdgeTypes()
      .then((types) => {
        if (cancelled) return;
        setEdgeTypeOptions(types);
        if (!types.includes(edgeType)) setEdgeType(types[0] ?? "cites");
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : defineSourceText("Failed to load edge types"),
        );
      });
    return () => {
      cancelled = true;
    };
  }, [open, edgeTypeOptions, edgeType]);

  const sourceLocatorLabel =
    sourceAsset && citation.locator
      ? citationLocatorFormatter(sourceAsset.kind)(citation.locator)
      : null;
  const citingLocatorLabel =
    sides.citingAsset && citation.target_locator
      ? citationLocatorFormatter(sides.citingAsset.kind)(
          citation.target_locator,
        )
      : null;

  const handleSubmit = async () => {
    const body: CitationUpdate = {};
    if (edgeType !== citation.edge_type) body.edge_type = edgeType;
    if (
      sourceEditable &&
      target &&
      sourceAsset &&
      (target.kind !== sourceAsset.kind || target.id !== sourceAsset.id)
    ) {
      body.cited_asset = { kind: target.kind, id: target.id };
      body.cited_locator = null;
    } else if (clearSourceLocation) {
      body.cited_locator = null;
    }
    if (clearCitingLocation) {
      body.citing_locator = null;
    }
    if (Object.keys(body).length === 0) {
      onOpenChange(false);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await patchCitation(citation.edge_id, body);
      emitCitationChanged(citation.edge_id);
      showSuccessToast("Citation updated");
      onOpenChange(false);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to update citation"),
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{i18nT("Edit citation")}</DialogTitle>
          <DialogDescription>
            {i18nT("Update this citation's source and relationship label.")}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          {sourceEditable ? (
            <div>
              <label className="text-sm font-medium" htmlFor="edit-cite-source">
                {i18nT("Source")}
              </label>
              <AssetPickerInput
                value={target}
                onChange={setTarget}
                projectIdFilter={projectId}
                testId="edit-cite-source"
                disabled={submitting}
              />
            </div>
          ) : sourceAsset && sourceMeta ? (
            <div className="rounded border border-border bg-muted/30 px-3 py-2 text-sm">
              <div className="text-xs text-muted-foreground">
                {i18nT("Source")}
              </div>
              <div className="font-medium">
                {formatAssetLabel(
                  citation.other_name,
                  sourceAsset.kind,
                  sourceAsset.id,
                )}
              </div>
            </div>
          ) : null}
          <div>
            <label
              className="text-sm font-medium"
              htmlFor="edit-cite-edge-type"
            >
              {i18nT("Relationship")}
            </label>
            <select
              id="edit-cite-edge-type"
              data-testid="edit-cite-edge-type"
              className="mt-1 w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
              value={edgeType}
              onChange={(e) => setEdgeType(e.target.value)}
              disabled={submitting}
            >
              {(edgeTypeOptions ?? [citation.edge_type]).map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </div>
          {sourceLocatorLabel ? (
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={clearSourceLocation}
                onChange={(e) => setClearSourceLocation(e.target.checked)}
                disabled={submitting}
              />
              {i18nRich("Clear source location ( {value0} )", {
                value0: sourceLocatorLabel,
              })}
            </label>
          ) : null}
          {citingLocatorLabel ? (
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={clearCitingLocation}
                onChange={(e) => setClearCitingLocation(e.target.checked)}
                disabled={submitting}
              />
              {i18nRich("Clear cited claim location ( {value0} )", {
                value0: citingLocatorLabel,
              })}
            </label>
          ) : null}
          {error ? (
            <p className="text-sm text-destructive" role="alert">
              {error}
            </p>
          ) : null}
        </div>
        <DialogFooter>
          <Button
            variant="ghost"
            onClick={() => onOpenChange(false)}
            disabled={submitting}
          >
            {i18nT("Cancel")}
          </Button>
          <Button onClick={handleSubmit} disabled={submitting}>
            {submitting ? i18nT("Saving...") : i18nT("Save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
