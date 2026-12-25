import type { MutableRefObject, ReactNode } from "react";
import type { ActiveWorkEntry } from "@/hooks/useProjectActiveWork";
import type { WorkspaceCommandHandler } from "./workspaceCommandTypes";

export interface WorkspaceRendererArgs {
  workspaceData: Record<string, unknown> | null;
  commandRef?: MutableRefObject<WorkspaceCommandHandler | null>;
  contextRef?: MutableRefObject<(() => Record<string, unknown>) | null>;
  refreshRef?: MutableRefObject<(() => void) | null>;
  pushSnapshot?: (data: Record<string, unknown>) => void;
  conversationId?: string | null;
  standalone?: boolean;
  activeWork?: ActiveWorkEntry[] | null;
}

export type WorkspaceRenderer = (args: WorkspaceRendererArgs) => ReactNode;
