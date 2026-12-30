import { useEffect, useState, type ReactNode } from "react";
import {
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { apiFetch } from "@/api/client";
import { getViewAs } from "@/api/viewAs";
import { useActiveProject } from "@/hooks/useActiveProject";
import { useHasLeft } from "@/hooks/useHasLeft";
import { useConversations } from "@/providers/ConversationsProvider";
import { useI18n } from "@/lib/i18n";
import { Button } from "@/components/ui/button";
import { createWorkspaceConversationOnce } from "./workspaceTabRequests";

/** Resolve a project entry before mounting the chat and its saved workspace tabs. */
export function ResearchConversationEntry({
  children,
}: {
  children: ReactNode;
}) {
  const { projectId: routeProjectId } = useParams();
  const { activeProjectId } = useActiveProject();
  const projectId = routeProjectId ?? activeProjectId;
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const hasLeft = useHasLeft();
  const { refresh } = useConversations();
  const { hash } = useLocation();
  const { t } = useI18n();
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const explicit =
    Boolean(params.get("conversation")) || params.get("new") === "1";
  useEffect(() => {
    if (explicit || !projectId) return;
    const controller = new AbortController();
    setError("");
    void apiFetch<{ id: string; updated_at: string }[]>(
      `/research/conversations?project_id=${encodeURIComponent(projectId)}`,
      { signal: controller.signal },
    )
      .then(async (rows) => {
        if (controller.signal.aborted) return;
        const latest = rows.reduce<(typeof rows)[number] | undefined>(
          (last, row) =>
            !last || row.updated_at > last.updated_at ? row : last,
          undefined,
        );
        const next = new URLSearchParams(params);
        if (!latest && getViewAs()) {
          // Viewing as someone is read only: open an unsaved chat instead
          // of creating one the session would refuse.
          next.set("new", "1");
        } else {
          const conversation =
            latest ?? (await createWorkspaceConversationOnce(projectId));
          if (controller.signal.aborted) return;
          if (!latest) void refresh();
          next.set("conversation", conversation.id);
        }
        if (hasLeft()) return;
        // A resumed conversation reopens its own tabs; only a chat with
        // nothing to restore starts on the Library.
        if (!latest && !next.has("page") && !next.has("workspace_kind"))
          next.set("page", `/projects/${projectId}/workspace`);
        navigate({ search: next.toString(), hash }, { replace: true });
      })
      .catch((cause) => {
        if (!controller.signal.aborted)
          setError(
            cause instanceof Error ? cause.message : t("Could not load chats"),
          );
      });
    return () => controller.abort();
  }, [explicit, projectId, params, hash, hasLeft, navigate, refresh, retry, t]);
  if (explicit || !projectId) return children;
  return error ? (
    <div className="flex h-full items-center justify-center gap-3 p-4">
      <p role="alert" className="text-sm text-destructive">
        {error}
      </p>
      <Button variant="outline" onClick={() => setRetry((value) => value + 1)}>
        {t("Retry")}
      </Button>
    </div>
  ) : (
    <div className="h-full" aria-busy="true" aria-label={t("Loading chat")} />
  );
}
