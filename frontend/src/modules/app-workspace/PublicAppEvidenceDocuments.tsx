import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/api/client";
import { extractErrorMessage } from "@/api/response";
import { Button } from "@/components/ui/button";
import { Pill } from "@/components/ui/pill";
import { SearchField } from "@/components/ui/search-field";
import { ErrorNote } from "@/components/ui/section";
import { SkeletonRows } from "@/components/ui/skeleton-patterns";
import { useI18n } from "@/lib/i18n";
import {
  updatePublicAppEvidenceDocuments,
  type PublicAppEvidenceDocument,
  type PublicAppPublicationState,
} from "./appPublication";

interface ListedDocument {
  id: string;
  title: string | null;
}

const PAGE = 200;

/** Every document of ``projectIds`` the signed-in person can list, page by page. */
function useProjectDocuments(projectIds: string[]): {
  documents: ListedDocument[];
  loading: boolean;
  failed: boolean;
} {
  const [documents, setDocuments] = useState<ListedDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const key = projectIds.join(",");
  useEffect(() => {
    const controller = new AbortController();
    async function loadProject(projectId: string) {
      const found: ListedDocument[] = [];
      for (let offset = 0; ; offset += PAGE) {
        const params = new URLSearchParams({
          project_id: projectId,
          offset: String(offset),
          limit: String(PAGE),
        });
        const page = await apiFetch<ListedDocument[]>(`/documents?${params}`, {
          signal: controller.signal,
        });
        found.push(...page);
        if (page.length < PAGE) return found;
      }
    }
    // Projects load side by side; each pages through all of its documents.
    const load = () =>
      Promise.all(key.split(",").filter(Boolean).map(loadProject)).then(
        (lists) => lists.flat(),
      );
    setLoading(true);
    setFailed(false);
    load()
      .then((loaded) => {
        setDocuments(loaded);
        setLoading(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFailed(true);
        setLoading(false);
      });
    return () => controller.abort();
  }, [key]);
  return { documents, loading, failed };
}

/**
 * The documents a published app releases to its viewers as evidence: pick,
 * save, and see whether each one is reaching them. A viewer reads a released
 * document's pages and the quotes cited from it, and nothing of any other
 * document.
 */
export function PublishedAppEvidenceDocuments({
  workspaceId,
  projectIds,
  released,
  onSaved,
}: {
  workspaceId: string;
  /** The app's own project and the source projects it reads now. */
  projectIds: string[];
  released: PublicAppEvidenceDocument[];
  onSaved: (state: PublicAppPublicationState) => void;
}) {
  const { t: i18nT } = useI18n();
  const { documents, loading, failed } = useProjectDocuments(projectIds);
  const saved = useMemo(
    () => new Set(released.map((document) => document.document_id)),
    [released],
  );
  const [selected, setSelected] = useState<string[]>(() => [...saved]);
  const selectedSet = useMemo(() => new Set(selected), [selected]);
  const [filter, setFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changed =
    selected.length !== saved.size || selected.some((id) => !saved.has(id));
  const byId = new Map(
    released.map((document) => [document.document_id, document]),
  );
  const choices = useMemo(() => {
    const listed = new Set(documents.map((document) => document.id));
    // A released document the person can no longer list stays so it can be withdrawn.
    const unlisted = released
      .filter((document) => !listed.has(document.document_id))
      .map((document) => ({
        id: document.document_id,
        title: document.title,
      }));
    return [...documents, ...unlisted];
  }, [documents, released]);
  const needle = filter.trim().toLowerCase();
  const shown = needle
    ? choices.filter((document) =>
        (document.title ?? "").toLowerCase().includes(needle),
      )
    : choices;
  const toggle = (id: string, on: boolean) =>
    setSelected((current) =>
      on ? [...current, id] : current.filter((value) => value !== id),
    );

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const next = await updatePublicAppEvidenceDocuments(
        workspaceId,
        selected,
      );
      // The parent keys this panel on the saved releases, so it remounts with them.
      onSaved(next);
    } catch (failure) {
      setError(
        extractErrorMessage(
          failure,
          i18nT("The evidence documents could not be saved."),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3 text-sm">
      <p className="text-xs leading-relaxed text-muted-foreground">
        {i18nT(
          "Viewers of the app see a value's source quote and page only for the documents you release here. They never get the original file. If you lose access to a document, the app stops showing it.",
        )}
      </p>
      {failed ? (
        <ErrorNote>{i18nT("The app's documents could not be loaded.")}</ErrorNote>
      ) : loading ? (
        <SkeletonRows
          label={i18nT("Loading documents")}
          count={4}
          density="compact"
        />
      ) : choices.length === 0 ? (
        <div className="rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-4 text-center text-xs text-muted-foreground">
          {i18nT("The app's projects have no documents yet.")}
        </div>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-3">
            <SearchField
              label={i18nT("Filter documents")}
              placeholder={i18nT("Filter documents")}
              value={filter}
              onValueChange={setFilter}
              density="compact"
              className="min-w-[180px] flex-1"
            />
            <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
              {i18nT("{value0} of {value1} documents released", {
                value0: String(selected.length),
                value1: String(choices.length),
              })}
            </span>
          </div>
          {shown.length === 0 ? (
            <div className="rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-4 text-center text-xs text-muted-foreground">
              {i18nT("No matching documents.")}
            </div>
          ) : (
            <ul className="max-h-64 divide-y divide-border/50 overflow-y-auto rounded-xl border border-border/60 bg-background">
              {shown.map((document) => {
                const checked = selectedSet.has(document.id);
                const state = byId.get(document.id);
                return (
                  <li key={document.id}>
                    <label className="flex cursor-pointer items-center gap-3 px-3.5 py-2 text-meta transition-colors hover:bg-surface-hover has-[:checked]:bg-primary/[0.05] has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60">
                      <input
                        type="checkbox"
                        className="h-4 w-4 shrink-0 cursor-pointer accent-primary"
                        checked={checked}
                        disabled={busy}
                        onChange={(event) =>
                          toggle(document.id, event.target.checked)
                        }
                      />
                      <span className="min-w-0 flex-1 break-words">
                        {document.title ?? i18nT("A document you cannot read")}
                      </span>
                      {state && checked ? (
                        <Pill tone={state.released ? "good" : "warn"}>
                          {state.released
                            ? i18nT("Shown to viewers")
                            : i18nT("Not reaching viewers")}
                        </Pill>
                      ) : null}
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}
      {error ? <ErrorNote>{error}</ErrorNote> : null}
      {changed ? (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-border/60 bg-surface-sunken px-3.5 py-2">
          <span className="text-xs text-muted-foreground">
            {i18nT("Unsaved evidence changes")}
          </span>
          <Button
            type="button"
            size="xs"
            disabled={busy}
            onClick={() => void save()}
          >
            {i18nT("Save evidence documents")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
