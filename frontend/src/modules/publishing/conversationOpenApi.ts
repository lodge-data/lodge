import { apiFetch } from "@/api/client";

import type { WorkspaceKind } from "./api";

export interface ArtifactSeededConversation {
  id: string;
  project_id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
  seeded_from_artifact_id: string | null;
}

export interface SeededConversation extends ArtifactSeededConversation {
  seeded_workspace_kind: WorkspaceKind | null;
  seeded_workspace_id: string | null;
}

export async function openArtifactInNewChat(
  artifactId: string,
  title?: string,
): Promise<ArtifactSeededConversation> {
  return apiFetch<ArtifactSeededConversation>(
    `/research/conversations/from-artifact/${artifactId}`,
    {
      method: "POST",
      body: JSON.stringify({ title }),
    },
  );
}

export async function openWorkspaceInNewChat(
  kind: WorkspaceKind,
  workspaceId: string,
  title?: string,
): Promise<SeededConversation> {
  return apiFetch<SeededConversation>(
    `/research/conversations/from-workspace`,
    {
      method: "POST",
      body: JSON.stringify({
        workspace_kind: kind,
        workspace_id: workspaceId,
        title,
      }),
    },
  );
}
