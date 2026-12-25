import { describe, expect, it } from "vitest";
import type { Citation } from "@/modules/lineage/api";
import {
  entityMediaCitations,
  entityMediaKind,
  entityMediaUrl,
  operationalMediaMetadata,
} from "./entityMedia";

function citation(overrides: Partial<Citation> = {}): Citation {
  return {
    edge_id: "edge-1",
    direction: "incoming",
    other_kind: "file",
    other_id: "file-1",
    other_name: "Site overview",
    accessible: true,
    edge_type: "evidence_for",
    locator: null,
    target_locator: { property: "media" },
    emitter_kind: "user_direct",
    model_id: null,
    conversation_id: null,
    created_by: "user-1",
    other_metadata: null,
    ...overrides,
  };
}

describe("entity media", () => {
  it("only treats explicit accessible file evidence as entity media", () => {
    const valid = citation();
    const rows = entityMediaCitations([
      valid,
      citation({ edge_id: "other-property", target_locator: { property: "photo" } }),
      citation({ edge_id: "document", other_kind: "document" }),
      citation({ edge_id: "restricted", accessible: false }),
    ]);

    expect(rows).toEqual([valid]);
  });

  it("reads typed operational media metadata without exposing raw storage shape", () => {
    expect(
      operationalMediaMetadata({
        id: "file-1",
        name: "Gate image",
        filename: "gate.png",
        content_type: "image/png",
        extra_metadata: {
          operational_media: {
            caption: "Gate opened",
            role: "after",
            collection_id: "gate-change",
          },
        },
      }),
    ).toMatchObject({
      caption: "Gate opened",
      role: "after",
      collection_id: "gate-change",
    });
  });

  it("reads policy-filtered media metadata delivered with a citation", () => {
    expect(
      operationalMediaMetadata(
        citation({
          other_metadata: {
            operational_media: {
              caption: "Seal changed",
              source_class: "observed",
            },
          },
        }),
      ),
    ).toMatchObject({ caption: "Seal changed", source_class: "observed" });
  });

  it("builds the existing authenticated project-file content URL", () => {
    expect(entityMediaUrl("project-1", "file-1")).toContain(
      "/projects/project-1/files/file-1/content",
    );
  });

  it("classifies citation media from policy-filtered content type metadata", () => {
    expect(entityMediaKind(citation({ other_metadata: { content_type: "video/mp4" } }))).toBe("video");
    expect(entityMediaKind(citation({ other_metadata: { content_type: "image/jpeg" } }))).toBe("image");
    expect(entityMediaKind(citation({ other_metadata: { content_type: "application/pdf" } }))).toBe("document");
    expect(entityMediaKind(citation({ other_metadata: { content_type: "text/csv" } }))).toBe("unsupported");
  });
});
