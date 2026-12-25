import { apiFetch } from "@/api/client";

export interface ProjectDocumentChunk {
  id: string;
  document_id: string;
  chunk_index: number;
  content: string;
  token_count: number;
}

export function listProjectDocumentChunks(documentId: string) {
  return apiFetch<ProjectDocumentChunk[]>(`/documents/${documentId}/chunks`);
}
