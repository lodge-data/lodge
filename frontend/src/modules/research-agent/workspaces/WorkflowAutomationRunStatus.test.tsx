import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineRunRead,
} from "@/modules/pipelines/api";
import { WorkflowAutomationRunStatus } from "./WorkflowAutomationRunStatus";

it("calls an unstarted run queued without naming a downstream step as current work", () => {
  const definition = {
    nodes: [{ node_key: "mapping", display_name: "Update records" }],
  } as unknown as ManagedPipelineDefinition;
  const run = {
    status: "pending",
    nodes: [{ node_key: "mapping", status: "pending" }],
  } as unknown as ManagedPipelineRunRead;
  const markup = renderToStaticMarkup(
    <WorkflowAutomationRunStatus definition={definition} run={run} />,
  );
  expect(markup).toContain("Main run queued");
  expect(markup).toContain("Waiting for a worker");
  expect(markup).not.toContain("Update records");
  expect(markup).not.toContain("Main run in progress");
});
