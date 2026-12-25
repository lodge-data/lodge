import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  archiveFunction,
  getManagedPipelineGraph,
  listFunctionsForDefinition,
} from "@/modules/pipelines/managedPipelineRunsApi";
import { promoteConversationAsset } from "@/modules/research-agent/conversationAssetsApi";

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("pipeline API", () => {
  it("archives a generated function through the ontology endpoint", async () => {
    const fetchSpy = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          id: "function-1",
          name: "Compile report",
          description: null,
          settings_schema: {},
          input_schema: [],
          output_schema: [],
          package_requirements: [],
          package_requests: [],
          source_code: "def run(context):\n    return {'outputs': []}\n",
          created_at: "2026-06-08T00:00:00Z",
          updated_at: "2026-06-08T12:00:00Z",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json" },
        },
      );
    });
    vi.stubGlobal("fetch", fetchSpy);

    const response = await archiveFunction("function-1");

    expect(response.id).toBe("function-1");
    expect(fetchSpy).toHaveBeenCalledOnce();
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/ontology/functions/function-1");
    expect(init.method).toBe("PATCH");
    // Archive takes no body; the route ignores one.
    expect(init.body).toBeUndefined();
  });

  it("lists functions for the requested definition", async () => {
    const fetchSpy = vi.fn(async () =>
      new Response("[]", {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchSpy);

    await listFunctionsForDefinition("definition-1");

    expect(fetchSpy).toHaveBeenCalledOnce();
    const [url] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toContain(
      "/ontology/functions/by-definition/definition-1",
    );
  });

  it("promotes uploaded chat attachments through the conversation asset endpoint", async () => {
    const fetchSpy = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          id: "asset-1",
          project_id: "project-1",
          conversation_id: "conversation-1",
          asset_kind: "document",
          asset_id: "document-1",
          display_name: "Prior audit report.pdf",
          summary: "Uploaded chat attachment",
          metadata_json: {
            source: "research_chat_upload",
            upload_status: "pending_embedding",
          },
          use_for: "Use as a chat attachment",
        }),
        {
          status: 201,
          headers: { "Content-Type": "application/json" },
        },
      );
    });
    vi.stubGlobal("fetch", fetchSpy);

    const response = await promoteConversationAsset("conversation-1", {
      asset_kind: "document",
      asset_id: "document-1",
      display_name: "Prior audit report.pdf",
      summary: "Uploaded chat attachment",
      metadata_json: {
        source: "research_chat_upload",
        upload_status: "pending_embedding",
      },
    });

    expect(response.asset_kind).toBe("document");
    expect(fetchSpy).toHaveBeenCalledOnce();
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/research/conversations/conversation-1/assets");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      asset_kind: "document",
      asset_id: "document-1",
      display_name: "Prior audit report.pdf",
      summary: "Uploaded chat attachment",
      metadata_json: {
        source: "research_chat_upload",
        upload_status: "pending_embedding",
      },
    });
  });
});

describe("pipeline graph detail", () => {
  it.each(["canvas", "full"] as const)(
    "requests the selected graph view: %s",
    async (view) => {
      const fetchSpy = vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ nodes: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
      vi.stubGlobal("fetch", fetchSpy);
      if (view === "full") {
        await getManagedPipelineGraph("definition-1", { view: "full" });
      } else {
        await getManagedPipelineGraph("definition-1");
      }
      expect(fetchSpy.mock.calls[0][0]).toContain(
        `/admin/pipelines/definitions/definition-1/graph?view=${view}`,
      );
    },
  );
});
