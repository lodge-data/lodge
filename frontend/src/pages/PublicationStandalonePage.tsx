import { IconAlertTriangle, IconLoader2 } from "@tabler/icons-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { apiFetch } from "@/api/client";
import {
  AppHistoryBackButton,
  useAppNavigationHistory,
} from "@/modules/navigation/AppNavigationHistory";
import { CitationChip, EmbedBody, type EmbedPayload } from "@/pages/EmbedPage";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface PublicationDetail {
  id: string;
  project_id: string;
  source_type: string | null;
  source_name_at_publish: string | null;
  label: string;
  description: string | null;
  citation_metadata: EmbedPayload["citation_metadata"];
  payload: EmbedPayload["payload"];
}

function toContentPayload(publication: PublicationDetail): EmbedPayload {
  return {
    asset_kind: "published_dataset",
    content_mode: "snapshot",
    label: publication.label,
    description: publication.description,
    source_name_at_publish: publication.source_name_at_publish,
    source_type: publication.source_type,
    citation_metadata: publication.citation_metadata ?? null,
    payload: publication.payload ?? null,
    expires_at: null,
  };
}

export function PublicationStandalonePage() {
  const { t: i18nT } = useI18n();
  const { projectId, publicationId } = useParams<{
    projectId: string;
    publicationId: string;
  }>();
  const [publication, setPublication] = useState<PublicationDetail | null>(
    null,
  );
  const [status, setStatus] = useState<"loading" | "ready" | "error">(
    "loading",
  );
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const { setCurrentLabel } = useAppNavigationHistory();

  useEffect(() => {
    if (!publicationId) return;
    const controller = new AbortController();
    queueMicrotask(() => {
      if (controller.signal.aborted) return;
      setStatus("loading");
      setErrorMessage(null);
    });
    apiFetch<PublicationDetail>(`/publications/${publicationId}`, {
      signal: controller.signal,
    })
      .then((row) => {
        if (controller.signal.aborted) return;
        setPublication(row);
        setStatus("ready");
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setErrorMessage(err instanceof Error ? err.message : String(err));
        setStatus("error");
      });
    return () => controller.abort();
  }, [publicationId]);

  useEffect(() => {
    if (publication?.label) setCurrentLabel(publication.label);
  }, [publication?.label, setCurrentLabel]);

  const contentPayload = useMemo(
    () => (publication ? toContentPayload(publication) : null),
    [publication],
  );
  const title =
    contentPayload?.citation_metadata?.title ??
    contentPayload?.label ??
    defineSourceText("Publication");

  if (!publicationId) {
    return (
      <PublicationError
        projectId={projectId}
        message={defineSourceText("Publication ID missing from URL.")}
      />
    );
  }

  if (status === "loading") {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-muted-foreground">
        <IconLoader2 className="h-5 w-5 animate-spin" />
        <span className="text-sm">{i18nT("Loading publication...")}</span>
      </div>
    );
  }

  if (status === "error" || !contentPayload) {
    return (
      <PublicationError
        projectId={projectId}
        message={errorMessage ?? defineSourceText("The publication may have been deleted.")}
      />
    );
  }

  return (
    <div className="-m-4 flex h-[calc(100%+2rem)] flex-col bg-background">
      <header className="flex shrink-0 items-start justify-between gap-3 border-b border-border px-4 py-2.5">
        <div className="flex min-w-0 items-start gap-3">
          <AppHistoryBackButton
            fallbackPath={
              projectId
                ? `/projects/${projectId}/publications/${publicationId}`
                : "/artifacts"
            }
            className="mt-0.5 shrink-0 rounded border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-surface-hover hover:text-foreground"
          />
          <div className="min-w-0">
            <h1 className="truncate text-sm font-semibold text-foreground">
              {title}
            </h1>
            {contentPayload.source_name_at_publish ? (
              <p className="truncate text-xs text-muted-foreground">
                {contentPayload.source_name_at_publish}
              </p>
            ) : null}
          </div>
        </div>
        <CitationChip meta={contentPayload.citation_metadata} />
      </header>
      <main className="min-h-0 flex-1 overflow-hidden">
        <EmbedBody payload={contentPayload} />
      </main>
    </div>
  );
}

function PublicationError({
  projectId,
  message,
}: {
  projectId: string | undefined;
  message: string;
}) {
  const { t: i18nT } = useI18n();
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 px-8 text-center text-foreground">
      <IconAlertTriangle className="h-8 w-8 text-amber-500" />
      <div className="font-medium">
        {i18nT("Could not load this publication.")}
      </div>
      <div className="max-w-xl text-sm text-muted-foreground">{message}</div>
      {projectId ? (
        <Link
          to={`/projects/${projectId}/workspace`}
          className="text-sm text-primary underline-offset-2 hover:underline"
        >
          {i18nT("Back to project")}
        </Link>
      ) : null}
    </div>
  );
}
