import { expect, it, vi } from "vitest";
import { createAssetReads } from "../../../../sdks/typescript/src/assets";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { createPipelineRuns } from "../../../../sdks/typescript/src/pipelines";
import { createPublicAppDispatcher } from "./publicAppBridge";
import type {
  PublicAppOperationCredentials,
  PublicAppRoute,
  PublicAppViewing,
} from "./publicAppBridge";

const TOKEN = `exapp_${"b".repeat(48)}`;
const VIDEO_ID = "00000000-0000-4000-8000-000000000201";
const FILE_ID = "00000000-0000-4000-8000-000000000202";
const SESSION_ID = "00000000-0000-4000-8000-000000000203";
const FOLDER_ID = "00000000-0000-4000-8000-000000000204";
const DEF_ID = "00000000-0000-4000-8000-000000000205";
const RUN_ID = "00000000-0000-4000-8000-000000000206";

const MEMBER_OPERATION_ROUTES: PublicAppRoute[] = [
  { method: "GET", path: "/videos", source_path: "/projects/{project_id}/videos" },
  {
    method: "GET",
    path: "/videos/{video_id}",
    source_path: "/projects/{project_id}/videos/{video_id}",
  },
  {
    method: "GET",
    path: "/files/{file_id}/storyboard",
    source_path: "/projects/{project_id}/files/{file_id}/storyboard",
  },
  {
    method: "GET",
    path: "/files/{file_id}/storyboard/{sheet}",
    source_path: "/projects/{project_id}/files/{file_id}/storyboard/{sheet}",
  },
  {
    method: "GET",
    path: "/files/upload/limits",
    source_path: "/projects/{project_id}/files/upload/limits",
  },
  {
    method: "GET",
    path: "/files/upload/sessions",
    source_path: "/projects/{project_id}/files/upload/sessions",
  },
  {
    method: "POST",
    path: "/files/upload/sessions",
    source_path: "/projects/{project_id}/files/upload/sessions",
  },
  {
    method: "GET",
    path: "/files/upload/sessions/{session_id}",
    source_path: "/projects/{project_id}/files/upload/sessions/{session_id}",
  },
  {
    method: "GET",
    path: "/files/upload/sessions/{session_id}/checksums",
    source_path: "/projects/{project_id}/files/upload/sessions/{session_id}/checksums",
  },
  {
    method: "PUT",
    path: "/files/upload/sessions/{session_id}/chunks/{chunk_index}",
    source_path: "/projects/{project_id}/files/upload/sessions/{session_id}/chunks/{chunk_index}",
  },
  {
    method: "POST",
    path: "/files/upload/sessions/{session_id}/finalize",
    source_path: "/projects/{project_id}/files/upload/sessions/{session_id}/finalize",
  },
  {
    method: "DELETE",
    path: "/files/upload/sessions/{session_id}",
    source_path: "/projects/{project_id}/files/upload/sessions/{session_id}",
  },
  {
    method: "POST",
    path: "/files/upload",
    source_path: "/projects/{project_id}/files/upload",
  },
  {
    method: "POST",
    path: "/files/{file_id}/promote",
    source_path: "/projects/{project_id}/files/{file_id}/promote",
  },
  {
    method: "GET",
    path: "/pipeline-triggers",
    source_path: "/projects/{project_id}/pipeline-triggers",
  },
  {
    method: "POST",
    path: "/pipeline-triggers/{definition_id}/{trigger_key}/runs",
    source_path: "/projects/{project_id}/pipeline-triggers/{definition_id}/{trigger_key}/runs",
  },
  {
    method: "GET",
    path: "/pipeline-runs",
    source_path: "/projects/{project_id}/pipeline-runs",
  },
  {
    method: "GET",
    path: "/pipeline-runs/{run_id}",
    source_path: "/projects/{project_id}/pipeline-runs/{run_id}",
  },
  {
    method: "POST",
    path: "/pipeline-runs/{run_id}/cancel",
    source_path: "/projects/{project_id}/pipeline-runs/{run_id}/cancel",
  },
  {
    method: "POST",
    path: "/app-workspaces/fetch",
    source_path: "/app-workspaces/fetch",
  },
];

function setup(
  responses: Record<string, unknown | ((init?: RequestInit) => Response)>,
  options: {
    operationRoutes?: PublicAppRoute[];
    operationCredentials?: PublicAppOperationCredentials | null;
    viewing?: PublicAppViewing;
  } = {},
) {
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "https://lodge.test");
    const route = url.pathname.replace(`/api/public-apps/${TOKEN}`, "");
    const key = `${init?.method ?? "GET"} ${route}`;
    if (!(key in responses)) throw new Error(`unexpected request: ${key}`);
    const value = responses[key];
    if (typeof value === "function") return value(init);
    return value instanceof Response ? value.clone() : Response.json(value);
  });
  const writer =
    options.operationCredentials === null
      ? undefined
      : (options.operationCredentials ?? {
          acquire: vi.fn(async () => "lov_member"),
          invalidate: vi.fn(),
        });
  const dispatch = createPublicAppDispatcher({
    token: TOKEN,
    routes: [],
    operationRoutes: options.operationRoutes ?? MEMBER_OPERATION_ROUTES,
    visitorId: null,
    operationCredentials: writer,
    fetchImpl: fetchImpl as typeof fetch,
    viewing: options.viewing,
  });
  const signal = new AbortController().signal;
  const transport = {
    get: (path: string, query?: Record<string, unknown>) =>
      dispatch({ type: "rpc", id: 1, method: "api", args: { method: "GET", path, query } }, signal),
    post: (
      path: string,
      query?: Record<string, unknown>,
      body?: unknown,
      opts?: { folderId?: string; approval?: string },
    ) =>
      dispatch(
        {
          type: "rpc",
          id: 1,
          method: "api",
          args: {
            method: "POST",
            path,
            query,
            body,
            ...(opts?.folderId ? { folderId: opts.folderId } : {}),
            ...(opts?.approval ? { approval: opts.approval } : {}),
          },
        },
        signal,
      ),
    patch: (path: string, query?: Record<string, unknown>, body?: unknown) =>
      dispatch(
        { type: "rpc", id: 1, method: "api", args: { method: "PATCH", path, query, body } },
        signal,
      ),
    delete: (path: string, query?: Record<string, unknown>) =>
      dispatch(
        { type: "rpc", id: 1, method: "api", args: { method: "DELETE", path, query } },
        signal,
      ),
    getBinary: (path: string, query?: Record<string, unknown>) =>
      dispatch({ type: "rpc", id: 1, method: "apiBinary", args: { path, query } }, signal) as Promise<{
        status: number;
        buffer: ArrayBuffer;
        contentType: string;
        headers: Record<string, string | null>;
      }>,
    uploadPart: (path: string, file: Blob, sha256: string) =>
      dispatch({ type: "rpc", id: 1, method: "apiUpload", args: { path, file, sha256 } }, signal),
    upload: (path: string, file: Blob, filename: string) =>
      dispatch(
        { type: "rpc", id: 1, method: "apiUpload", args: { path, file, filename } },
        signal,
      ),
  };
  return {
    assets: createAssetReads(transport, CURRENT_PROJECT),
    pipelines: createPipelineRuns(transport, CURRENT_PROJECT),
    dispatch,
    fetchImpl,
    signal,
  };
}

it("reads videos, storyboards, and storyboard binary sheets via the operation credential", async () => {
  const jpeg = new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);
  const app = setup({
    "GET /videos": [{ id: VIDEO_ID, name: "Game 1", source_file_id: FILE_ID }],
    [`GET /videos/${VIDEO_ID}`]: { id: VIDEO_ID, name: "Game 1", source_file_id: FILE_ID },
    [`GET /files/${FILE_ID}/storyboard`]: {
      status: "ready",
      version: 1,
      tile_width: 160,
      tile_height: 90,
      columns: 2,
      rows: 2,
      times: [0],
      sheet_count: 1,
      overview: [0],
    },
    [`GET /files/${FILE_ID}/storyboard/0`]: new Response(jpeg, {
      status: 200,
      headers: { "Content-Type": "image/jpeg" },
    }),
  });

  expect(await app.assets.listVideos()).toHaveLength(1);
  expect((await app.assets.getVideo(VIDEO_ID)).id).toBe(VIDEO_ID);
  expect((await app.assets.getVideoStoryboard(FILE_ID)).status).toBe("ready");
  const sheet = await app.assets.getVideoStoryboardSheet(FILE_ID, 0);
  expect(sheet.contentType).toBe("image/jpeg");
  expect(new Uint8Array(sheet.buffer)).toEqual(jpeg);
  for (const [, init] of app.fetchImpl.mock.calls) {
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer lov_member");
  }
});

it("runs chunked upload, folder-scoped finalization, promotion, cancel, and pipelines", async () => {
  const bytes = new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8]);
  const blob = new Blob([bytes], { type: "video/mp4" });
  const app = setup({
    "GET /files/upload/limits": {
      max_file_bytes: 10_000_000,
      chunk_bytes: 1024,
      direct_upload_bytes: 1024,
      session_ttl_seconds: 3600,
    },
    "POST /files/upload/sessions": {
      id: SESSION_ID,
      status: "open",
      filename: "game.mp4",
      content_type: "video/mp4",
      size_bytes: bytes.byteLength,
      chunk_bytes: 1024,
      received_bytes: 0,
      next_chunk_index: 0,
      file_id: null,
      phase: null,
      processed_bytes: 0,
      error_message: null,
      expires_at: null,
      created_at: null,
      completed_file: null,
    },
    [`PUT /files/upload/sessions/${SESSION_ID}/chunks/0`]: (
      init: RequestInit | undefined,
    ) => {
      const headers = init?.headers as Record<string, string>;
      expect(headers["Content-Type"]).toBe("application/octet-stream");
      expect(headers["X-Lodge-SHA256"]).toMatch(/^[0-9a-f]{64}$/);
      return Response.json({
        id: SESSION_ID,
        status: "open",
        filename: "game.mp4",
        content_type: "video/mp4",
        size_bytes: bytes.byteLength,
        chunk_bytes: 1024,
        received_bytes: bytes.byteLength,
        next_chunk_index: 1,
        file_id: null,
        phase: null,
        processed_bytes: 0,
        error_message: null,
        expires_at: null,
        created_at: null,
        completed_file: null,
      });
    },
    [`POST /files/upload/sessions/${SESSION_ID}/finalize`]: (
      init: RequestInit | undefined,
    ) => {
      const headers = init?.headers as Record<string, string>;
      expect(headers["X-Lodge-Library-Folder"]).toBe(FOLDER_ID);
      return Response.json({
        id: SESSION_ID,
        status: "completed",
        filename: "game.mp4",
        content_type: "video/mp4",
        size_bytes: bytes.byteLength,
        chunk_bytes: 1024,
        received_bytes: bytes.byteLength,
        next_chunk_index: 1,
        file_id: FILE_ID,
        phase: null,
        processed_bytes: bytes.byteLength,
        error_message: null,
        expires_at: null,
        created_at: null,
        completed_file: { id: FILE_ID, name: "game.mp4", filename: "game.mp4" },
      });
    },
    [`POST /files/${FILE_ID}/promote`]: (init: RequestInit | undefined) => {
      const headers = init?.headers as Record<string, string>;
      expect(headers["X-Lodge-Library-Folder"]).toBe(FOLDER_ID);
      return Response.json({
        target_kind: "video",
        status: "created",
        job_id: null,
        assets: [{ kind: "video", id: VIDEO_ID, name: "game.mp4" }],
      });
    },
    [`DELETE /files/upload/sessions/${SESSION_ID}`]: (
      init: RequestInit | undefined,
    ) => {
      expect(init?.body).toBeUndefined();
      return new Response(null, { status: 204 });
    },
    "GET /pipeline-triggers": [
      { definition_id: DEF_ID, trigger_key: "add_game", name: "Process", input_schema: {} },
    ],
    [`POST /pipeline-triggers/${DEF_ID}/add_game/runs`]: {
      id: RUN_ID,
      definition_id: DEF_ID,
      status: "queued",
      error: null,
      cancel_requested: false,
      nodes: [],
      inputs: { video_id: VIDEO_ID },
      created_at: "2026-12-27T00:00:00Z",
    },
    [`GET /pipeline-runs/${RUN_ID}`]: {
      id: RUN_ID,
      definition_id: DEF_ID,
      status: "running",
      error: null,
      cancel_requested: false,
      nodes: [],
      inputs: { video_id: VIDEO_ID },
      created_at: "2026-12-27T00:00:00Z",
    },
    [`POST /pipeline-runs/${RUN_ID}/cancel`]: { status: "cancel_requested" },
  });

  const limits = await app.assets.getUploadLimits();
  expect(limits.chunk_bytes).toBe(1024);

  const file = await app.assets.uploadFile(blob, { filename: "game.mp4", folderId: FOLDER_ID });
  expect(file.id).toBe(FILE_ID);

  const promoted = await app.assets.promoteFile(FILE_ID, { folderId: FOLDER_ID });
  expect(promoted.target_kind).toBe("video");

  await app.assets.cancelFileUpload(SESSION_ID);

  const triggers = await app.pipelines.listPipelineTriggers();
  expect(triggers[0].trigger_key).toBe("add_game");
  const started = await app.pipelines.startPipelineRun(DEF_ID, "add_game", {
    video_id: VIDEO_ID,
  });
  expect(started.id).toBe(RUN_ID);
  expect((await app.pipelines.getPipelineRun(RUN_ID)).status).toBe("running");
  expect(await app.pipelines.cancelPipelineRun(RUN_ID)).toEqual({ status: "cancel_requested" });
});

it("forwards allowlisted outbound fetches via the member operation credential", async () => {
  const app = setup({
    "POST /app-workspaces/fetch": (init: RequestInit | undefined) => {
      expect(JSON.parse(String(init?.body))).toEqual({
        url: "https://site.api.espn.com/game",
        method: "GET",
        headers: {},
        body: null,
      });
      return Response.json({
        status: 200,
        url: "https://site.api.espn.com/game",
        headers: {},
        body: '{"ok":true}',
        truncated: false,
      });
    },
  });
  const res = await app.dispatch(
    {
      type: "rpc",
      id: 1,
      method: "fetch",
      args: { url: "https://site.api.espn.com/game" },
    },
    app.signal,
  );
  expect(res).toMatchObject({ status: 200, body: '{"ok":true}' });
});

it("refuses uploads when routes are absent, invalid, or under view-as", async () => {
  const withoutRoutes = setup({}, { operationRoutes: [] });
  const blob = new Blob([new Uint8Array([1, 2, 3])]);
  await expect(
    withoutRoutes.dispatch(
      {
        type: "rpc",
        id: 1,
        method: "apiUpload",
        args: { path: `/projects/${CURRENT_PROJECT}/files/upload`, file: blob, filename: "a.mp4" },
      },
      withoutRoutes.signal,
    ),
  ).rejects.toThrow("Uploads are not available in a public app.");

  const viewing = setup(
    {},
    {
      viewing: {
        headers: { "X-Lodge-View-As": "lva_test" },
        readOnlyMessage: "Read only while viewing.",
      },
    },
  );
  await expect(viewing.assets.listVideos()).rejects.toThrow("Read only while viewing.");

  const invalid = setup({});
  await expect(
    invalid.dispatch(
      {
        type: "rpc",
        id: 1,
        method: "apiUpload",
        args: {
          path: `/projects/${CURRENT_PROJECT}/files/upload/sessions/${SESSION_ID}/chunks/0`,
          file: blob,
          sha256: "not-hex",
        },
      },
      invalid.signal,
    ),
  ).rejects.toThrow("Upload chunks require a SHA-256 digest.");
});
