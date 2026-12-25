import { IconLoader2 } from "@tabler/icons-react";
import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { getViewAs } from "@/api/viewAs";
import { ErrorView } from "@/modules/asset-info/AssetInfoLayout";
import { openDocumentWorkspaceForSource } from "@/modules/document-workspaces/api";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function DocumentOpenRedirectPage() {
  const { t: i18nT } = useI18n();
  const { projectId, assetId: documentId } = useParams<{
    projectId: string;
    assetId: string;
  }>();
  const location = useLocation();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const requestKeyRef = useRef<string | null>(null);
  const openPromiseRef = useRef<ReturnType<
    typeof openDocumentWorkspaceForSource
  > | null>(null);

  useEffect(() => {
    if (!projectId || !documentId) return;
    // Opening finds or creates the document's workspace, a change a view-as
    // session may not make. The document's own page reads it instead.
    if (getViewAs()) {
      navigate(
        `/projects/${projectId}/documents/${documentId}${location.search}${location.hash}`,
        { replace: true },
      );
      return;
    }
    const requestKey = `${projectId}:${documentId}`;
    if (requestKeyRef.current !== requestKey) {
      requestKeyRef.current = requestKey;
      openPromiseRef.current = openDocumentWorkspaceForSource(
        projectId,
        documentId,
      );
    }
    const openPromise = openPromiseRef.current;
    if (openPromise === null) return;
    let cancelled = false;
    (async () => {
      try {
        const workspace = await openPromise;
        if (cancelled) return;
        navigate(
          `/projects/${projectId}/document-workspaces/${workspace.id}/edit${location.search}${location.hash}`,
          { replace: true },
        );
      } catch (err) {
        if (!cancelled) {
          openPromiseRef.current = null;
          setError(
            err instanceof Error
              ? err.message
              : defineSourceText("Failed to open a document workspace"),
          );
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, documentId, location.search, location.hash, navigate]);

  if (!projectId || !documentId) {
    return <ErrorView message={defineSourceText("Missing URL params")} />;
  }
  if (error) return <ErrorView message={error} />;
  return (
    <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
      <IconLoader2 className="h-4 w-4 animate-spin" />
      {i18nT("Opening document workspace...")}
    </div>
  );
}
