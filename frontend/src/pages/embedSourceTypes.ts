import type { PublicationSourceType } from "@/modules/publishing/api";

const EMBED_SOURCE_TYPE_FLAGS = {
  network: true,
  document_workspace: true,
  spreadsheet: true,
  transform: true,
} as const satisfies Record<PublicationSourceType, true>;

export const EMBED_SOURCE_TYPES = Object.keys(
  EMBED_SOURCE_TYPE_FLAGS,
) as PublicationSourceType[];

export type EmbedSourceType = keyof typeof EMBED_SOURCE_TYPE_FLAGS;
