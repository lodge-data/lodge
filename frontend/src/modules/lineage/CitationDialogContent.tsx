import { IconMapPin } from "@tabler/icons-react";
import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  AssetPickerInput,
  type AssetPickerValue,
} from "@/components/shared/AssetPickerInput";
import { Button } from "@/components/ui/button";
import {
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type { AssetKind } from "@/modules/workspace/api";
import { ASSET_KIND_META } from "@/modules/workspace/assetKindMeta";
import {
  fetchAssetCitations,
  fetchCitationEdgeTypes,
  postCitation,
  type Citation,
  type CitationCreated,
} from "./api";
import { CitationActions } from "./CitationActions";
import { CitationContextMenu } from "./CitationContextMenu";
import { CitationHoverPreview } from "./CitationHoverPreview";
import { CITATION_CHANGED_EVENT } from "./citationEvents";
import { buildPickModeSearch } from "./usePickMode";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface Props {
  citingAsset: { kind: AssetKind; id: string };
  onCreated?: (edge: CitationCreated) => void;
}

/** Heavy cite-source dialog body. Loaded only after ``CitationButton`` opens. */
export function CitationDialogContent({ citingAsset, onCreated }: Props) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const meta = ASSET_KIND_META[citingAsset.kind];
  const citingId = citingAsset.id;
  const [target, setTarget] = useState<AssetPickerValue | null>(null);
  const [edgeType, setEdgeType] = useState<string>("cites");
  const [edgeTypeOptions, setEdgeTypeOptions] = useState<string[] | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outgoing, setOutgoing] = useState<Citation[] | null>(null);
  const [outgoingLoading, setOutgoingLoading] = useState(false);

  const kind = citingAsset.kind;
  const navigate = useNavigate();
  const { projectId } = useParams<{ projectId: string }>();

  // Load the user's existing citations *from* this asset so the
  // dialog can show "what you've already cited" alongside the picker
  // for adding new ones. Filtered server-side to ``user_direct`` so
  // system/agent citations don't crowd the panel.
  //
  // Direction note: Lodge's edge model points upstream→downstream
  // in *data flow* terms — for a citation edge, the cited asset is
  // upstream (its content flows into the citer's claims) and the
  // citing asset is downstream. So when this asset cites something
  // else, the edge is ``incoming`` to this asset in the endpoint's
  // semantics. Counter-intuitive but consistent with how
  // ``record_citations`` writes the edge (``target_kind = citer``).
  const refreshOutgoing = useCallback(() => {
    setOutgoingLoading(true);
    fetchAssetCitations(kind, citingId, {
      direction: "incoming",
      emitterKind: "user_direct",
      limit: 50,
    })
      .then((r) => setOutgoing(r.citations))
      .catch(() => setOutgoing([]))
      .finally(() => setOutgoingLoading(false));
  }, [citingId, kind]);

  useEffect(() => {
    if (edgeTypeOptions !== null) return;
    let cancelled = false;
    fetchCitationEdgeTypes()
      .then((types) => {
        if (cancelled) return;
        setEdgeTypeOptions(types);
        if (!types.includes(edgeType)) {
          setEdgeType(types[0] ?? "cites");
        }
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
  }, [edgeTypeOptions, edgeType]);

  useEffect(() => {
    if (outgoing === null) refreshOutgoing();
  }, [outgoing, refreshOutgoing]);

  useEffect(() => {
    const onChanged = () => refreshOutgoing();
    window.addEventListener(CITATION_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(CITATION_CHANGED_EVENT, onChanged);
  }, [refreshOutgoing]);

  function reset() {
    setTarget(null);
    setEdgeType("cites");
    setError(null);
  }

  async function handleSubmit() {
    if (!target || !citingId) return;
    setSubmitting(true);
    setError(null);
    try {
      const edge = await postCitation({
        citing_asset: { kind: citingAsset.kind, id: citingId },
        cited_asset: { kind: target.kind, id: target.id },
        edge_type: edgeType,
      });
      onCreated?.(edge);
      // Refresh the outgoing list so the new citation appears
      // immediately in the "Your citations" panel; keep the dialog
      // open so the user can see their addition land + add another.
      refreshOutgoing();
      reset();
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : defineSourceText("Failed to record citation"),
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <DialogContent>
      <DialogHeader>
        <DialogTitle>{i18nT("Cite a source")}</DialogTitle>
        <DialogDescription>
          {i18nRich(
            "Add a citation from this {value0} to another asset in the same project. Use Add location to open the source and click the exact cell, row, paragraph, node, or feature.",
            { value0: i18nT(meta.displayName).toLocaleLowerCase() },
          )}
        </DialogDescription>
      </DialogHeader>

      <div className="space-y-3">
        <OutgoingCitationsPanel
          citations={outgoing}
          loading={outgoingLoading}
          projectId={projectId}
          citingAsset={{ kind, id: citingId }}
        />
        <div>
          <label className="text-sm font-medium" htmlFor="cite-target">
            {i18nT("Source")}
          </label>
          <AssetPickerInput
            value={target}
            onChange={setTarget}
            projectIdFilter={projectId}
            testId="cite-target-picker"
          />
        </div>
        <div>
          <label className="text-sm font-medium" htmlFor="cite-edge-type">
            {i18nT("Relationship")}
          </label>
          <select
            id="cite-edge-type"
            data-testid="cite-edge-type"
            className="mt-1 w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
            value={edgeType}
            onChange={(e) => setEdgeType(e.target.value)}
          >
            {(edgeTypeOptions ?? [i18nT("cites")]).map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>
        {error && (
          <p
            className="text-sm text-destructive"
            data-testid="cite-error"
            role="alert"
          >
            {error}
          </p>
        )}
      </div>

      <DialogFooter>
        <DialogClose asChild>
          <Button variant="ghost" disabled={submitting}>
            {i18nT("Cancel")}
          </Button>
        </DialogClose>
        {(() => {
          // "Add location" navigates the user to the cited asset's
          // detail page in pick mode so they can click a specific
          // paragraph / cell / row / etc. Only offered when (a) a
          // target is picked, (b) the project context is known, and
          // (c) the target's kind has a pick-mode posture beyond
          // "none" — kinds marked ``"none"`` don't support structured
          // location picking and we hide the affordance.
          const targetMeta = target ? ASSET_KIND_META[target.kind] : undefined;
          const canPick =
            !!target &&
            !!projectId &&
            targetMeta !== undefined &&
            targetMeta.pickMode !== "none";
          if (!canPick) return null;
          return (
            <Button
              variant="outline"
              onClick={() => {
                if (!target || !projectId) return;
                const search = buildPickModeSearch({
                  citingAsset: { kind, id: citingId },
                  edgeType,
                });
                // Prefer ``pickPath`` over ``detailPath``: kinds
                // whose detail page is a hub (lists of related
                // chats/lineage, not the editable surface) opt
                // into the standalone workspace route where the
                // actual cells/rows/cells live so the user can
                // click to produce a locator.
                const base = targetMeta.pickPath
                  ? targetMeta.pickPath(projectId, target.id)
                  : targetMeta.detailPath(projectId, target.id);
                navigate(`${base}${search}`);
              }}
              data-testid="cite-add-location"
            >
              <IconMapPin className="size-4" />
              {i18nRich("Add location")}
            </Button>
          );
        })()}
        <Button
          onClick={handleSubmit}
          disabled={!target || submitting}
          data-testid="cite-submit"
        >
          {submitting ? i18nT("Saving…") : i18nT("Cite")}
        </Button>
      </DialogFooter>
    </DialogContent>
  );
}

interface OutgoingCitationsPanelProps {
  citations: Citation[] | null;
  loading: boolean;
  projectId: string | undefined;
  citingAsset: { kind: AssetKind; id: string };
}

/** Small inline list of "what this asset cites" that sits above the
 * picker in the cite-button dialog. Renders one row per outgoing
 * user-direct citation, with the cited asset's name (or a redacted
 * placeholder when cross-project access redacts it) and the edge-type
 * label. Empty + loading states stay quiet — no big spinner; this is
 * a secondary affordance, not the dialog's primary action. */
function OutgoingCitationsPanel({
  citations,
  loading,
  projectId,
  citingAsset,
}: OutgoingCitationsPanelProps) {
  const { t: i18nT } = useI18n();
  if (loading && citations === null) {
    return (
      <div
        className="text-xs text-muted-foreground"
        data-testid="outgoing-citations-loading"
      >
        {i18nT("Loading your citations…")}
      </div>
    );
  }
  if (!citations || citations.length === 0) {
    return null;
  }
  return (
    <div
      className="rounded border border-border bg-muted/30 p-2"
      data-testid="outgoing-citations-panel"
    >
      <div className="mb-1 text-xs font-medium text-muted-foreground">
        {i18nT("Your citations from this asset ( {value0} )", {
          value0: citations.length,
        })}
      </div>
      <ul className="space-y-1">
        {citations.map((c) => (
          <OutgoingCitationRow
            key={c.edge_id}
            citation={c}
            projectId={projectId}
            citingAsset={citingAsset}
          />
        ))}
      </ul>
    </div>
  );
}

function OutgoingCitationRow({
  citation,
  projectId,
  citingAsset,
}: {
  citation: Citation;
  projectId: string | undefined;
  citingAsset: { kind: AssetKind; id: string };
}) {
  const otherMeta = ASSET_KIND_META[citation.other_kind];
  const Icon = otherMeta?.Icon;
  const label =
    citation.accessible && citation.other_name
      ? citation.other_name
      : defineSourceText("(no access)");
  const row = (
    <li
      className="flex items-center gap-2 text-xs"
      data-testid="outgoing-citation-row"
      tabIndex={0}
    >
      {Icon ? (
        <Icon className={`size-3.5 ${otherMeta.accentTextClass}`} />
      ) : null}
      <span className="truncate">{label}</span>
      <span className="ml-auto text-muted-foreground">
        {citation.edge_type}
      </span>
      {projectId ? (
        <CitationActions
          citation={citation}
          projectId={projectId}
          attachedAsset={citingAsset}
          compact
        />
      ) : null}
    </li>
  );
  if (!projectId) return row;
  return (
    <CitationHoverPreview
      citation={citation}
      projectId={projectId}
      attachedAsset={citingAsset}
    >
      <CitationContextMenu
        citation={citation}
        projectId={projectId}
        attachedAsset={citingAsset}
      >
        {row}
      </CitationContextMenu>
    </CitationHoverPreview>
  );
}
