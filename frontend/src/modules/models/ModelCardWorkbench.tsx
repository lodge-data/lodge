import { IconEdit } from "@tabler/icons-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { defineText, formatDateTime, useI18n } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";
import {
  createModelCardRevision,
  fetchModelCard,
  type ModelAsset,
  type ModelCard,
  type ModelCardWrite,
  type ModelVersion,
} from "./api";
import { MODEL_CARD_REVIEW_STATUS_LABELS } from "./modelCardPresentation";
import { ModelCardDocument } from "./ModelCardDocument";
import { ModelCardRevisionDialog } from "./ModelCardRevisionDialog";

interface Props {
  model: ModelAsset;
  versions: ModelVersion[];
  card: ModelCard | null;
  history: ModelCard[];
  onChanged: (card: ModelCard) => void;
  error?: string | null;
  onRetry?: () => void;
  historyLoading?: boolean;
  versionsLoading?: boolean;
}

const VERSION_STATE_LABELS: Record<ModelVersion["state"], LocalizedText> = {
  candidate: defineText("Candidate"),
  approved: defineText("Approved"),
  retired: defineText("Retired"),
};

const fieldClass =
  "h-7 rounded border border-input bg-background px-2 text-xs focus:outline-none focus:ring-2 focus:ring-ring";

export function ModelCardWorkbench({
  model,
  versions,
  card,
  history,
  onChanged,
  error: loadError,
  onRetry,
  historyLoading = false,
  versionsLoading = false,
}: Props) {
  const { locale, t: i18nT } = useI18n();
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [working, setWorking] = useState<ModelCard | null>(card);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => setWorking(card), [card]);
  useEffect(() => setSelectedVersionId(""), [model.id]);

  async function selectVersion(value: string) {
    setSelectedVersionId(value);
    setLoading(true);
    try {
      setWorking(await fetchModelCard(model.id, value || undefined));
    } catch (reason) {
      toast.error(
        reason instanceof Error
          ? reason.message
          : i18nT("Failed to load model card"),
      );
    } finally {
      setLoading(false);
    }
  }

  async function save(draft: ModelCardWrite) {
    setSaving(true);
    setError(null);
    try {
      // The draft keeps the shown card's version: "Latest card" can show any version's card,
      // and a revision continues that card rather than starting a whole-model one.
      const next = await createModelCardRevision(model.id, draft);
      setWorking(next);
      onChanged(next);
      setEditing(false);
      toast.success(i18nT("Model card revision saved"));
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : i18nT("Failed to save model card"),
      );
    } finally {
      setSaving(false);
    }
  }

  if (loadError && !loading) {
    return (
      <div className="flex items-center gap-2 p-3 text-xs" role="alert">
        <span className="text-destructive">{loadError}</span>
        {onRetry ? (
          <Button size="sm" variant="outline" onClick={onRetry}>
            {i18nT("Retry")}
          </Button>
        ) : null}
      </div>
    );
  }
  if (!working || loading) {
    return (
      <div className="p-3 text-xs text-muted-foreground">
        {i18nT("Loading model card…")}
      </div>
    );
  }
  const versionLabel = (version: ModelVersion) =>
    i18nT("Version {value0}", { value0: version.version });
  const versionsById = new Map(
    versions.map((version) => [version.id, version]),
  );
  const describedVersion = working.model_version_id
    ? versionsById.get(working.model_version_id)
    : undefined;
  // Every version gets its own card, so revision numbers restart at 1 per version.
  // A history row names the version its card documents, or the numbers read as duplicates.
  const cardSubject = (item: ModelCard) => {
    if (!item.model_version_id) return i18nT("Whole model");
    const version = versionsById.get(item.model_version_id);
    return version ? versionLabel(version) : versionsLoading ? i18nT("Loading…") : i18nT("Unlisted version");
  };
  return (
    <div
      className="@container h-full min-h-0 min-w-0 overflow-auto"
      data-testid="model-card-workbench"
    >
      <div className="grid min-w-0 @4xl:grid-cols-[minmax(0,1fr)_18rem]">
        <ModelCardDocument
          card={working}
          className="min-w-0"
          actions={
            <>
              <select
                className={`${fieldClass} max-w-40`}
                value={selectedVersionId}
                onChange={(event) => void selectVersion(event.target.value)}
                aria-label={i18nT("Model card scope")}
                disabled={versionsLoading}
                aria-busy={versionsLoading}
              >
                <option value="">{i18nT("Latest card")}</option>
                {versions.map((version) => (
                  <option key={version.id} value={version.id}>
                    {versionLabel(version)} ·{" "}
                    {i18nT(VERSION_STATE_LABELS[version.state])}
                  </option>
                ))}
              </select>
              <Button
                size="sm"
                variant="outline"
                onClick={() => setEditing(true)}
              >
                <IconEdit className="h-3.5 w-3.5" />
                {i18nT("Revise")}
              </Button>
            </>
          }
        />
        <aside className="grid min-w-0 content-start border-t @xl:max-@4xl:grid-cols-2 @4xl:sticky @4xl:top-0 @4xl:self-start @4xl:border-l @4xl:border-t-0">
          <section className="px-3 py-2 @xl:max-@4xl:border-r">
            <h3 className="text-xs font-semibold">
              {i18nT("Card governance")}
            </h3>
            <dl className="mt-2 grid grid-cols-[6.5rem_minmax(0,1fr)] gap-y-1 text-caption">
              <dt className="text-muted-foreground">{i18nT("Describes")}</dt>
              <dd>{cardSubject(working)}</dd>
              <dt className="text-muted-foreground">{i18nT("Card review")}</dt>
              <dd>
                {i18nT(MODEL_CARD_REVIEW_STATUS_LABELS[working.review_status])}
              </dd>
              {describedVersion ? (
                <>
                  <dt className="text-muted-foreground">
                    {i18nT("Version state")}
                  </dt>
                  <dd>{i18nT(VERSION_STATE_LABELS[describedVersion.state])}</dd>
                </>
              ) : null}
              <dt className="text-muted-foreground">{i18nT("Risk")}</dt>
              <dd className="capitalize">{working.risk_rating}</dd>
              <dt className="text-muted-foreground">
                {i18nT("Card revision")}
              </dt>
              <dd>{working.id ? working.revision : i18nT("Unsaved draft")}</dd>
            </dl>
          </section>
          <section className="min-w-0 border-t px-3 py-2 @xl:max-@4xl:border-t-0">
            <h3 className="text-xs font-semibold">
              {i18nT("Revision history")}
            </h3>
            {history.length === 0 ? (
              <p className="mt-2 text-caption text-muted-foreground">
                {historyLoading ? i18nT("Loading…") : i18nT("No saved revisions yet.")}
              </p>
            ) : (
              <ol className="mt-2 max-h-80 divide-y overflow-auto border-t">
                {history.map((item) => (
                  <li
                    key={item.id ?? `${item.model_version_id}-${item.revision}`}
                    aria-current={item.id === working.id ? "true" : undefined}
                    className={`px-1 py-1.5 text-caption ${
                      item.id === working.id ? "bg-muted" : ""
                    }`}
                  >
                    <div className="flex min-w-0 justify-between gap-2">
                      <strong className="min-w-0 truncate">
                        {cardSubject(item)} ·{" "}
                        {i18nT("Revision {value0}", { value0: item.revision })}
                      </strong>
                      <span className="shrink-0">
                        {i18nT(
                          MODEL_CARD_REVIEW_STATUS_LABELS[item.review_status],
                        )}
                      </span>
                    </div>
                    <span className="text-muted-foreground">
                      {item.created_at
                        ? formatDateTime(item.created_at, locale)
                        : i18nT("Unsaved draft")}
                    </span>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </aside>
      </div>
      <ModelCardRevisionDialog
        card={working}
        open={editing}
        busy={saving}
        error={error}
        onOpenChange={setEditing}
        onSave={(draft) => void save(draft)}
      />
    </div>
  );
}
