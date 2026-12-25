import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MutableRefObject,
} from "react";
import { DocumentWorkspaceWorkbench } from "@/modules/document-workspaces/DocumentWorkspaceWorkbench";
import type { WorkspaceCommandHandler } from "../workspaceCommandTypes";
import { useI18n } from "@/lib/i18n";

interface DocumentWorkspaceProps {
  initialData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
}

function workspaceIdFrom(data: Record<string, unknown> | null): string | null {
  const raw = data?.workspace_id ?? data?.workspaceId;
  return typeof raw === "string" && raw.length > 0 ? raw : null;
}

export function DocumentWorkspace({
  initialData,
  commandRef,
  contextRef,
  pushSnapshot,
}: DocumentWorkspaceProps) {
  const { t: i18nT } = useI18n();
  const [workspaceId, setWorkspaceId] = useState(() =>
    workspaceIdFrom(initialData),
  );
  const childCommandRef = useRef<
    ((command: Record<string, unknown>) => Promise<void> | void) | null
  >(null);
  const pendingCommandRef = useRef<Record<string, unknown> | null>(null);

  useEffect(() => {
    let cancelled = false;
    const nextWorkspaceId = workspaceIdFrom(initialData);
    if (nextWorkspaceId) {
      Promise.resolve().then(() => {
        if (!cancelled) setWorkspaceId(nextWorkspaceId);
      });
    }
    return () => {
      cancelled = true;
    };
  }, [initialData]);

  useEffect(() => {
    if (!commandRef) return;
    commandRef.current = (command: Record<string, unknown>) => {
      const nextWorkspaceId = workspaceIdFrom(command);
      if (nextWorkspaceId && nextWorkspaceId !== workspaceId) {
        pendingCommandRef.current = command;
        setWorkspaceId(nextWorkspaceId);
        return;
      }
      return childCommandRef.current?.(command);
    };
    return () => {
      commandRef.current = null;
    };
  }, [commandRef, workspaceId]);

  useEffect(() => {
    const pending = pendingCommandRef.current;
    if (!pending || !childCommandRef.current) return;
    const targetWorkspaceId = workspaceIdFrom(pending);
    if (targetWorkspaceId && targetWorkspaceId !== workspaceId) return;
    pendingCommandRef.current = null;
    void Promise.resolve(childCommandRef.current(pending));
  }, [workspaceId]);

  const pushDocumentSnapshot = useCallback(
    (data: Record<string, unknown>) => {
      if (!pushSnapshot) return;
      pushSnapshot({
        ...data,
        workspace_id: data.workspace_id ?? workspaceId,
      });
    },
    [pushSnapshot, workspaceId],
  );

  if (!workspaceId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {i18nT("Open a document workspace to edit collaboratively.")}
      </div>
    );
  }

  return (
    <DocumentWorkspaceWorkbench
      key={workspaceId}
      workspaceId={workspaceId}
      commandRef={childCommandRef}
      contextRef={contextRef}
      pushSnapshot={pushSnapshot ? pushDocumentSnapshot : undefined}
    />
  );
}
