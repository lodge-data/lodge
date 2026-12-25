/** Video reads shared by App Workspace and `client.assets(projectId)`. */

import type { BinaryAsset } from "./assets.js";
import type { MediaUrl, VideoRecord, VideoStoryboard } from "./asset_types.js";
import { integer, invalid, options, uuid } from "./asset_validation.js";
import type { BinaryTransport, ReadTransport } from "./transport.js";

/** Highest sheet index a storyboard request may name. */
const MAX_STORYBOARD_SHEET = 99_999;

type StoryboardWire =
  | {
      status: "ready";
      version: number;
      tile_width: number;
      tile_height: number;
      columns: number;
      rows: number;
      times: number[];
      sheet_count: number;
      overview: number[];
    }
  | { status: "pending" }
  | { status: "unavailable" };

function storyboardFromWire(wire: StoryboardWire): VideoStoryboard {
  if (wire.status === "pending" || wire.status === "unavailable")
    return { status: wire.status };
  if (wire.status !== "ready")
    throw new Error(
      `Unexpected storyboard status: ${String((wire as { status?: unknown }).status)}`,
    );
  return {
    status: "ready",
    tileWidth: wire.tile_width,
    tileHeight: wire.tile_height,
    columns: wire.columns,
    rows: wire.rows,
    times: wire.times,
    sheetCount: wire.sheet_count,
    overview: wire.overview,
  };
}

export function createVideoReads(
  transport: ReadTransport & BinaryTransport,
  projectId: string,
) {
  return {
    /**
     * A file-scoped URL for streaming and seeking audio or video by byte range.
     * The URL carries its own credential; refresh it before `expiresAt`.
     */
    async getMediaUrl(fileId: string): Promise<MediaUrl> {
      const id = uuid(fileId, "fileId");
      const minted = (await transport.post(
        `/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(
          id,
        )}/media-url`,
        {},
        {},
        { read: true },
      )) as { url: string; content_type: string; expires_at: string };
      return {
        url: minted.url,
        contentType: minted.content_type,
        expiresAt: minted.expires_at,
      };
    },

    /**
     * Keyframe thumbnails for scrubbing a video. `pending` while the server
     * builds them (the first request starts the build); ask again later.
     * `unavailable` when the file has none and will not get any.
     */
    async getVideoStoryboard(fileId: string): Promise<VideoStoryboard> {
      const id = uuid(fileId, "fileId");
      const wire = (await transport.get(
        `/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(
          id,
        )}/storyboard`,
        {},
      )) as StoryboardWire;
      return storyboardFromWire(wire);
    },

    /**
     * One storyboard sheet: a JPEG grid of `columns` x `rows` tiles. Sheet
     * `sheetCount` is the overview sheet, holding the tiles `overview` names.
     */
    async getVideoStoryboardSheet(
      fileId: string,
      sheet: number,
    ): Promise<BinaryAsset> {
      const id = uuid(fileId, "fileId");
      if (sheet == null) invalid("sheet is required.");
      const index = integer(sheet, "sheet", 0, 0, MAX_STORYBOARD_SHEET);
      const response = await transport.getBinary(
        `/projects/${encodeURIComponent(projectId)}/files/${encodeURIComponent(
          id,
        )}/storyboard/${index}`,
        {},
      );
      if (response.status !== 200)
        throw new Error(
          `Storyboard sheet ${index} is not available (HTTP ${response.status}).`,
        );
      return {
        buffer: response.buffer,
        contentType: response.contentType || "image/jpeg",
      };
    },

    /** Project videos, or visible videos in a folder in creation order. */
    async listVideos(
      opts: { limit?: number; ownedInFolder?: string; inFolder?: string; after?: string } = {},
    ): Promise<VideoRecord[]> {
      const o = options(opts, "listVideos", ["limit", "ownedInFolder", "inFolder", "after"]);
      if (o.ownedInFolder != null && o.inFolder != null) invalid("Choose one folder filter.");
      if (o.after != null && o.ownedInFolder == null && o.inFolder == null)
        invalid("after requires a folder.");
      return (await transport.get(
        `/projects/${encodeURIComponent(projectId)}/videos`,
        {
          limit: integer(o.limit, "limit", 100, 1, 500),
          owned_in_folder: o.ownedInFolder == null ? undefined : uuid(o.ownedInFolder, "ownedInFolder"),
          in_folder: o.inFolder == null ? undefined : uuid(o.inFolder, "inFolder"),
          after: o.after == null ? undefined : uuid(o.after, "after"),
        },
      )) as VideoRecord[];
    },

    /** One video: its source file, duration and frame size. */
    async getVideo(videoId: string): Promise<VideoRecord> {
      const id = uuid(videoId, "videoId");
      return (await transport.get(
        `/projects/${encodeURIComponent(projectId)}/videos/${encodeURIComponent(
          id,
        )}`,
        {},
      )) as VideoRecord;
    },
  };
}
