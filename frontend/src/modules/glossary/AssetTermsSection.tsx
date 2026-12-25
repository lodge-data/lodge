import { IconBook2, IconLoader2, IconPlus, IconX } from "@tabler/icons-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { apiFetch } from "@/api/client";
import {
  AssetInfoSection,
  AssetInfoToolSkeleton,
} from "@/modules/asset-info/AssetInfoLayout";
import type { AssetTermsSummaryResponse } from "@/modules/asset-info/AssetInfoToolState";
import type { AssetKind } from "@/modules/workspace/api";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

type Term = AssetTermsSummaryResponse["assigned"][number];
type AssetTermsResponse = AssetTermsSummaryResponse;

interface Props {
  projectId: string | undefined;
  assetKind: AssetKind;
  assetId: string | undefined;
  initialData?: AssetTermsResponse | null;
}

/** Per-asset glossary term editor.
 *
 * Always-visible even with zero terms so operators can attach one
 * from the per-asset view. Render order: assigned chips (with
 * remove buttons) followed by an "add term" dropdown showing only
 * terms not already attached. */
export function AssetTermsSection({
  projectId,
  assetKind,
  assetId,
  initialData,
}: Props) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<
    | { status: "loading" }
    | { status: "ready"; data: AssetTermsResponse }
    | { status: "error"; message: LocalizedText }
  >(
    initialData
      ? { status: "ready", data: initialData }
      : { status: "loading" },
  );
  const [busy, setBusy] = useState(false);
  const [picked, setPicked] = useState("");

  const load = useCallback(async () => {
    if (!assetId) return;
    setState({ status: "loading" });
    try {
      const data = await apiFetch<AssetTermsResponse>(
        `/assets/${assetKind}/${assetId}/terms`,
      );
      setState({ status: "ready", data });
    } catch (err) {
      setState({
        status: "error",
        message:
          err instanceof Error
            ? err.message
            : defineText("Failed to load terms"),
      });
    }
  }, [assetKind, assetId]);

  useEffect(() => {
    if (initialData) {
      setState({ status: "ready", data: initialData });
      return;
    }
    load();
  }, [initialData, load]);

  const attach = useCallback(
    async (termId: string) => {
      if (!assetId) return;
      setBusy(true);
      try {
        const data = await apiFetch<AssetTermsResponse>(
          `/assets/${assetKind}/${assetId}/terms`,
          {
            method: "POST",
            body: JSON.stringify({ term_id: termId }),
          },
        );
        setState({ status: "ready", data });
        setPicked("");
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Attach failed"),
        );
      } finally {
        setBusy(false);
      }
    },
    [assetId, assetKind, i18nT],
  );

  const detach = useCallback(
    async (termId: string) => {
      if (!assetId) return;
      setBusy(true);
      try {
        await apiFetch<void>(
          `/assets/${assetKind}/${assetId}/terms/${termId}`,
          { method: "DELETE" },
        );
        await load();
      } catch (err) {
        toast.error(
          err instanceof Error ? err.message : i18nT("Detach failed"),
        );
      } finally {
        setBusy(false);
      }
    },
    [assetId, assetKind, i18nT, load],
  );

  const unassigned = useMemo(() => {
    if (state.status !== "ready") return [] as Term[];
    const assignedIds = new Set(state.data.assigned.map((t) => t.id));
    return state.data.available.filter((t) => !assignedIds.has(t.id));
  }, [state]);

  if (!projectId || !assetId) return null;
  if (state.status === "loading")
    return <AssetInfoToolSkeleton rows={4} compact />;
  if (state.status === "error") {
    return (
      <div className="min-w-0">
        <AssetInfoSection
          title={i18nT("Glossary terms")}
          data-testid="asset-terms-section"
        >
          <div className="text-sm text-destructive">{i18nT(state.message)}</div>
        </AssetInfoSection>
      </div>
    );
  }

  return (
    <div className="min-w-0">
      <AssetInfoSection
        title={i18nT("Glossary terms")}
        icon={<IconBook2 className="h-4 w-4" />}
        data-testid="asset-terms-section"
      >
        <div className="space-y-1.5">
          <div
            className="flex flex-wrap items-center gap-1"
            data-testid="asset-terms-chips"
          >
            {state.data.assigned.length === 0 ? (
              <span className="text-caption text-muted-foreground">
                {i18nT("No terms")}
              </span>
            ) : (
              state.data.assigned.map((t) => (
                <TermChip
                  key={t.id}
                  term={t}
                  disabled={busy}
                  onRemove={() => detach(t.id)}
                />
              ))
            )}
          </div>
          <div className="flex items-center gap-1">
            <select
              value={picked}
              onChange={(e) => setPicked(e.target.value)}
              className="h-7 min-w-0 flex-1 rounded-sm border border-border bg-background px-2 text-xs"
              data-testid="asset-terms-picker"
              aria-label={i18nT("Glossary term")}
            >
              <option value="">{i18nT("Pick a term…")}</option>
              {unassigned.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.term}
                </option>
              ))}
            </select>
            <button
              type="button"
              disabled={!picked || busy}
              onClick={() => picked && attach(picked)}
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-sm border border-border text-xs hover:bg-surface-hover disabled:opacity-50"
              data-testid="asset-terms-add"
              title={i18nT("Add glossary term")}
              aria-label={i18nT("Add glossary term")}
            >
              {busy ? (
                <IconLoader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <IconPlus className="h-3.5 w-3.5" />
              )}
            </button>
          </div>
        </div>
      </AssetInfoSection>
    </div>
  );
}

function TermChip({
  term,
  disabled,
  onRemove,
}: {
  term: Term;
  disabled: boolean;
  onRemove: () => void;
}) {
  const { t: i18nT } = useI18n();
  return (
    <span
      className="border-border bg-muted/40 text-foreground inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption"
      data-testid={`asset-term-${term.id}`}
      title={term.definition ?? undefined}
    >
      {term.term}
      <button
        type="button"
        onClick={onRemove}
        disabled={disabled}
        className="text-muted-foreground hover:text-destructive disabled:opacity-40"
        aria-label={i18nT("Remove {value0}", { value0: term.term })}
      >
        <IconX className="h-3 w-3" />
      </button>
    </span>
  );
}
