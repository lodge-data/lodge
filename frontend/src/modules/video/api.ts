import { fileContentUrl } from "@/api/browserUrls";
import { apiFetch } from "@/api/client";

export interface VideoAsset {
  id: string;
  project_id: string;
  name: string;
  source_file_id: string;
  content_type: string;
  size_bytes: number;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  technical_metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface VideoAnnotation {
  id: string;
  start_seconds: number;
  end_seconds: number | null;
  label: string;
  note: string;
  entity_id?: string | null;
  /** Set when a pipeline step placed the marker; null once a person edits it. */
  source?: string | null;
  /** The pipeline step that placed the marker; kept after edits. Server-set. */
  placed_by?: string | null;
}

export interface VideoWorkspaceRecord {
  id: string;
  project_id: string;
  video_id: string;
  name: string;
  description: string | null;
  transcript_text: string;
  annotations: VideoAnnotation[];
  settings_json: Record<string, unknown>;
  source_file_id: string;
  content_type: string;
  size_bytes: number;
  duration_seconds: number | null;
  width: number | null;
  height: number | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

/** The project's videos, newest first. Every video unless ``limit``
 *  is given: the source picker must be able to reach all of them. */
export function listVideos(
  projectId: string,
  options: { limit?: number; signal?: AbortSignal } = {},
) {
  const query = options.limit === undefined ? "" : `?limit=${options.limit}`;
  return apiFetch<VideoAsset[]>(`/projects/${projectId}/videos${query}`, {
    signal: options.signal,
  });
}

export function getVideo(projectId: string, videoId: string) {
  return apiFetch<VideoAsset>(`/projects/${projectId}/videos/${videoId}`);
}

export function openVideoWorkspace(
  projectId: string,
  videoId: string,
  folderId?: string,
) {
  return apiFetch<VideoWorkspaceRecord>(
    `/projects/${projectId}/video-workspaces/open-video/${videoId}`,
    {
      method: "POST",
      headers: folderId ? { "X-Lodge-Library-Folder": folderId } : undefined,
    },
  );
}

export function getVideoWorkspace(workspaceId: string) {
  return apiFetch<VideoWorkspaceRecord>(`/video-workspaces/${workspaceId}`);
}

export function updateVideoWorkspace(
  workspaceId: string,
  body: Partial<
    Pick<
      VideoWorkspaceRecord,
      "name" | "description" | "transcript_text" | "annotations"
    >
  >,
) {
  return apiFetch<VideoWorkspaceRecord>(`/video-workspaces/${workspaceId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function updateVideoTechnicalMetadata(
  projectId: string,
  videoId: string,
  body: { duration_seconds: number; width: number; height: number },
) {
  return apiFetch<VideoAsset>(`/projects/${projectId}/videos/${videoId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function videoContentUrl(projectId: string, fileId: string): string {
  return fileContentUrl(projectId, fileId);
}
