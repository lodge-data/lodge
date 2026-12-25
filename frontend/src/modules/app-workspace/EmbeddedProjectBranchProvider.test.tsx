import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { useProjectBranch } from "@/modules/branches/ProjectBranchContext";
import { EmbeddedProjectBranchProvider } from "./EmbeddedProjectBranchProvider";

const PROJECT_ID = "11111111-1111-4111-8111-111111111111";

function BranchState() {
  const branch = useProjectBranch();
  return (
    <span>
      {branch.projectId}:{branch.isBranch ? "branch" : "main"}:
      {branch.activeEnvironment?.id ?? "none"}
    </span>
  );
}

describe("EmbeddedProjectBranchProvider", () => {
  it("supplies the Main project context required by embedded spatial panes", () => {
    const markup = renderToStaticMarkup(
      <EmbeddedProjectBranchProvider projectId={PROJECT_ID}>
        <BranchState />
      </EmbeddedProjectBranchProvider>,
    );

    expect(markup).toContain(`${PROJECT_ID}:main:none`);
  });
});
