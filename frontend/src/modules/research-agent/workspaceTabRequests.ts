import { defineSourceText } from "@/lib/i18n";
import { apiFetch } from "@/api/client";
import { apiContextScope } from "@/api/readScope";
import { getViewAs } from "@/api/viewAs";
import { changeTabs } from "@/hooks/workspaceTabTransport";
import type {
  WorkspaceKind,
  WorkspaceTabsServerState,
} from "@/hooks/useWorkspaceTabs";
import type { ConversationForWorkspaceTabs } from "./ResearchViewModel";

const pendingConversationCreates = new Map<
  string,
  Promise<ConversationForWorkspaceTabs>
>();
const recentConversationCreates = new Map<
  string,
  { conversation: ConversationForWorkspaceTabs; expiresAt: number }
>();
const pendingTabOpens = new Map<string, Promise<void>>();
const recentTabOpens = new Set<string>();

export function createWorkspaceConversationOnce(
  projectId: string,
  forceNew = false,
): Promise<ConversationForWorkspaceTabs> {
  const scope = apiContextScope();
  const key = `${scope}:${projectId}`;
  const recent = recentConversationCreates.get(key);
  if (!forceNew && recent?.expiresAt && recent.expiresAt > Date.now()) {
    return Promise.resolve(recent.conversation);
  }
  recentConversationCreates.delete(key);
  const pending = pendingConversationCreates.get(key);
  if (pending) return pending;

  const request = apiFetch<ConversationForWorkspaceTabs>(
    "/research/conversations",
    {
      method: "POST",
      body: JSON.stringify({ project_id: projectId, title: null }),
    },
  )
    .then((conversation) => {
      if (scope !== apiContextScope())
        throw Error(defineSourceText("Could not start the chat. Try again."));
      recentConversationCreates.set(key, {
        conversation,
        expiresAt: Date.now() + 5_000,
      });
      return conversation;
    })
    .finally(() => pendingConversationCreates.delete(key));
  pendingConversationCreates.set(key, request);
  return request;
}

export function runWorkspaceTabOpenOnce(
  key: string,
  operation: () => Promise<void>,
): Promise<void> {
  if (recentTabOpens.has(key)) return Promise.resolve();
  const pending = pendingTabOpens.get(key);
  if (pending) return pending;

  const request = operation()
    .then(() => {
      recentTabOpens.add(key);
      window.setTimeout(() => recentTabOpens.delete(key), 2_000);
    })
    .finally(() => pendingTabOpens.delete(key));
  pendingTabOpens.set(key, request);
  return request;
}

export async function openConversationWorkspace({
  convId,
  kind,
  workspaceId,
  setActive,
  initialData,
  newTab = false,
  initialDataByKey,
  hydrateFromServer,
  pushSnapshot,
  isCurrent,
}: {
  isCurrent: () => boolean;
  convId: string;
  kind: WorkspaceKind;
  workspaceId: string;
  setActive: boolean;
  initialData?: Record<string, unknown>;
  newTab?: boolean;
  initialDataByKey: Map<string, Record<string, unknown>>;
  hydrateFromServer: (state: WorkspaceTabsServerState) => void;
  pushSnapshot: (tabId: string, data: Record<string, unknown>) => void;
}): Promise<void> {
  const workspaceKey = `${kind}:${workspaceId}`;
  if (initialData) {
    initialDataByKey.set(workspaceKey, initialData);
  }
  let opened: WorkspaceTabsServerState;
  try {
    opened = await changeTabs(convId, {
      op: "open",
      workspaceKind: kind,
      workspaceId,
      setActive,
      newTab,
    });
  } catch (error) {
    initialDataByKey.delete(workspaceKey);
    throw error;
  }
  // A view-as session has one set of tabs and no conversation to leave.
  if (!getViewAs() && !isCurrent()) {
    initialDataByKey.delete(workspaceKey);
    return;
  }
  hydrateFromServer(opened);
  if (initialData) {
    const tab = opened.tabs.find(
      (candidate) =>
        candidate.workspace_kind === kind &&
        candidate.workspace_id === workspaceId,
    );
    if (tab) pushSnapshot(tab.id, initialData);
  }
}

export async function ensureWorkspaceConversation({
  conversationId,
  urlConversationId,
  projectId,
  select,
  onCreated,
  forceNew = false,
}: {
  conversationId: string | null;
  urlConversationId: string | null;
  projectId: string | null;
  select: (id: string) => void;
  onCreated: (id: string) => void;
  forceNew?: boolean;
}): Promise<string> {
  if (conversationId) return conversationId;
  // Viewing as someone saves no chat: its tabs stay on this screen (see
  // changeTabs) and anything sent under the session's id is refused.
  const viewing = getViewAs();
  if (viewing) return viewing.sessionId;
  if (urlConversationId) {
    select(urlConversationId);
    return urlConversationId;
  }
  if (!projectId) throw Error(defineSourceText("No project selected"));
  const conversation = await createWorkspaceConversationOnce(
    projectId,
    forceNew,
  );
  select(conversation.id);
  onCreated(conversation.id);
  return conversation.id;
}
