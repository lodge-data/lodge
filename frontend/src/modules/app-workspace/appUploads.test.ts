import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";

import { dispatchAppApiUploadRpc } from "./appApiBinaryBridge";
import { dispatchAppApiRpc } from "./appApiProxyBridge";
import { createAssetReads } from "../../../../sdks/typescript/src/assets";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { createOperations } from "../../../../sdks/typescript/src/operations";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
  apiFetchCachedArrayBufferResult: vi.fn(),
  ApiRequestError: class extends Error {},
}));

const fetchMock = vi.mocked(apiFetch);
const signal = new AbortController().signal;
const FILE_ID = "a0000147-0000-4000-8000-000000000147";

/** The workspace modules over the host bridge, as appSdkModule wires them. */
const transport = {
  get: (path: string, query: Record<string, unknown>) =>
    dispatchAppApiRpc("project-1", { method: "GET", path, query }, signal),
  post: (path: string, query: Record<string, unknown>, body: unknown) =>
    dispatchAppApiRpc(
      "project-1",
      { method: "POST", path, query, body },
      signal,
    ),
  patch: (path: string, query: Record<string, unknown>, body: unknown) =>
    dispatchAppApiRpc(
      "project-1",
      { method: "PATCH", path, query, body },
      signal,
    ),
  delete: (path: string, query: Record<string, unknown>) =>
    dispatchAppApiRpc("project-1", { method: "DELETE", path, query }, signal),
  uploadPart: (path: string, file: Blob, sha256: string) =>
    dispatchAppApiUploadRpc("project-1", { path, file, sha256 }, signal),
  getBinary: () => Promise.reject(new Error("unused")),
  upload: (
    path: string,
    file: Blob,
    filename: string,
    fields?: Record<string, string>,
  ) =>
    dispatchAppApiUploadRpc(
      "project-1",
      { path, file, filename, ...(fields ? { fields } : {}) },
      signal,
    ),
};
const assets = createAssetReads(transport, CURRENT_PROJECT);
const operations = createOperations(transport, CURRENT_PROJECT);

describe("app uploads", () => {
  beforeEach(() => {
    fetchMock.mockReset();
  });

  it("stores the app's file in the workspace's own project", async () => {
    const id = "00000000-0000-4000-8000-000000000111";
    const plan = {
      id,
      status: "open",
      filename: "receipt.jpg",
      size_bytes: 3,
      chunk_bytes: 8,
      received_bytes: 0,
      next_chunk_index: 0,
    };
    fetchMock.mockImplementation(async (url) => {
      if (url.includes("/chunks/"))
        return { ...plan, received_bytes: 3, next_chunk_index: 1 };
      if (url.includes("/finalize"))
        return {
          ...plan,
          status: "completed",
          completed_file: { id: FILE_ID },
        };
      return plan;
    });
    const photo = new File([new Uint8Array([1, 2, 3])], "receipt.jpg", {
      type: "image/jpeg",
    });
    await expect(assets.uploadFile(photo)).resolves.toEqual({ id: FILE_ID });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/projects/project-1/files/upload/sessions?project_id=project-1",
    );
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(
      `/projects/project-1/files/upload/sessions/${id}/chunks/0`,
    );
    expect(init?.method).toBe("PUT");
    expect(init?.body).toBeInstanceOf(Blob);
    expect(init?.headers).toHaveProperty("X-Lodge-SHA256");
  });

  it("refuses any other upload route or a path in the name", async () => {
    const file = new Blob([new Uint8Array([1])]);
    await expect(
      dispatchAppApiUploadRpc(
        "project-1",
        { path: "/projects/other/files/upload", file, filename: "a.jpg" },
        signal,
      ),
    ).rejects.toThrow(/not available to apps/);
    await expect(
      dispatchAppApiUploadRpc(
        "project-1",
        {
          path: `/projects/${CURRENT_PROJECT}/files/upload`,
          file,
          filename: "..",
        },
        signal,
      ),
    ).rejects.toThrow(/filename is not valid/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("creates the object in the workspace's project, never one the app names", async () => {
    fetchMock.mockResolvedValue({ id: "entity-1" });

    await operations.createEntity({
      entityType: "receipt",
      name: "Receipt",
      evidenceFileIds: [FILE_ID],
    });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/ontology/entities?project_id=project-1");
    expect(JSON.parse(String(init?.body))).toEqual({
      project_id: "project-1",
      entity_type: "receipt",
      canonical_name: "Receipt",
      properties: {},
      evidence_file_ids: [FILE_ID],
    });

    await dispatchAppApiRpc(
      "project-1",
      {
        method: "POST",
        path: "/ontology/entities",
        body: {
          project_id: "project-2",
          entity_type: "receipt",
          canonical_name: "R",
        },
      },
      signal,
    );
    expect(
      JSON.parse(String(fetchMock.mock.calls[1][1]?.body)).project_id,
    ).toBe("project-1");
  });

  it("ingests a document into the workspace's project, never one the app names", async () => {
    fetchMock.mockResolvedValue({ document_id: FILE_ID, status: "indexed" });
    const pdf = new File([new Uint8Array([0x25, 0x50])], "report.pdf", {
      type: "application/pdf",
    });

    await expect(assets.uploadDocument(pdf)).resolves.toEqual({
      document_id: FILE_ID,
      status: "indexed",
    });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/documents/upload");
    const form = init?.body as FormData;
    expect(form.get("project_id")).toBe("project-1");
    // App-originated documents are marked so the server defers processing.
    expect(init?.headers).toEqual({ "X-Lodge-App-Workspace-Id": "app" });
    expect((form.get("file") as File).name).toBe("report.pdf");

    await dispatchAppApiUploadRpc(
      "project-1",
      {
        path: "/documents/upload",
        file: pdf,
        filename: "report.pdf",
        fields: { project_id: "project-2" },
      },
      signal,
    );
    const pinned = fetchMock.mock.calls[1][1]?.body as FormData;
    expect(pinned.getAll("project_id")).toEqual(["project-1"]);
  });

  it("refuses upload fields other than the document project", async () => {
    const file = new Blob([new Uint8Array([1])]);
    await expect(
      dispatchAppApiUploadRpc(
        "project-1",
        {
          path: "/documents/upload",
          file,
          filename: "a.pdf",
          fields: { tenant_id: "t" },
        },
        signal,
      ),
    ).rejects.toThrow(/Unknown apiUpload field/);
    await expect(
      dispatchAppApiUploadRpc(
        "project-1",
        {
          path: `/projects/${CURRENT_PROJECT}/files/upload`,
          file,
          filename: "a.jpg",
          fields: { project_id: "project-2" },
        },
        signal,
      ),
    ).rejects.toThrow(/Unknown apiUpload field/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("reads a document page and checks a quote in the workspace's project", async () => {
    fetchMock.mockResolvedValue({ status: "verified" });

    await assets.getDocumentPage(FILE_ID, 3);
    expect(fetchMock.mock.calls[0][0]).toBe(
      `/documents/${FILE_ID}/pages/3?project_id=project-1`,
    );

    await assets.verifyDocumentQuote(FILE_ID, {
      quote: "exact words",
      pageNumber: 3,
    });
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/documents/${FILE_ID}/verify-quote?project_id=project-1`);
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      quote: "exact words",
      page_number: 3,
    });
  });

  it("refuses a quote check that names no location or two", async () => {
    await expect(
      assets.verifyDocumentQuote(FILE_ID, { quote: "words" }),
    ).rejects.toThrow(/exactly one of pageNumber, chunkIndex or chunkId/);
    await expect(
      assets.verifyDocumentQuote(FILE_ID, {
        quote: "words",
        pageNumber: 1,
        chunkIndex: 0,
      }),
    ).rejects.toThrow(/exactly one of pageNumber, chunkIndex or chunkId/);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
