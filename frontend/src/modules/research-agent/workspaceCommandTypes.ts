import type { LocalizedText } from "@/lib/i18n";

export interface WorkspaceCommandResult {
  ok: boolean;
  message?: LocalizedText;
}

export type WorkspaceCommandHandler = (
  command: Record<string, unknown>,
) => void | WorkspaceCommandResult | Promise<void | WorkspaceCommandResult>;
