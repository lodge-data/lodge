import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ResearchCapabilities } from "./ResearchViewModel";
import { useResearchCapabilityWarning } from "./researchCapabilityWarning";
import { sourceText } from "@/lib/i18n";

function WarningProbe({
  capabilities,
}: {
  capabilities: ResearchCapabilities;
}) {
  const { warning } = useResearchCapabilityWarning(capabilities, "project-1");
  return (
    <span>{warning ? sourceText(warning.message) : "none"}</span>
  );
}

describe("useResearchCapabilityWarning", () => {
  it("does not interrupt chat when only semantic retrieval is unavailable", () => {
    const markup = renderToStaticMarkup(
      <WarningProbe
        capabilities={{
          agent_configured: true,
          agent_detail: null,
          embeddings_configured: false,
          embeddings_detail: "No embedding model configured",
        }}
      />,
    );

    expect(markup).toContain(">none</span>");
    expect(markup).not.toContain("Semantic document search");
  });

  it("still blocks chat when no agent model is configured", () => {
    const markup = renderToStaticMarkup(
      <WarningProbe
        capabilities={{
          agent_configured: false,
          agent_detail: "No agent model configured",
          embeddings_configured: false,
          embeddings_detail: null,
        }}
      />,
    );

    expect(markup).toContain("AI agent model is not configured");
  });

  it("leaves AI that is not connected to the workspace banner", () => {
    const markup = renderToStaticMarkup(
      <WarningProbe
        capabilities={{
          agent_configured: false,
          agent_detail: "No chat model is connected to this organization yet.",
          embeddings_configured: false,
          embeddings_detail: "No search model is connected to this organization yet.",
          ai_settings_path: "/admin/ai",
        }}
      />,
    );

    expect(markup).toContain(">none</span>");
  });
});
