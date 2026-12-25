// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ConnectorSchema } from "@/api/types";
import type { ManagedPipelineDefinition } from "@/modules/pipelines/api";
import { PipelineStepContext } from "@/modules/pipelines/inspectors/pipelineStepContext";
import { SchemaForm } from "./SchemaForm";
import { validateSchema } from "./schemaValidation";

const host = document.createElement("div");
const root = createRoot(host);

// A connector step whose league and game list come from the payload that
// starts the run, as a webhook-triggered pipeline saves them.
const schema: ConnectorSchema = {
  type: "object",
  required: ["league", "seed_items"],
  properties: {
    league: { type: "string", enum: ["mens-college-basketball"] },
    seed_items: { type: "array", items: { type: "string" } },
  },
};
const bound = {
  league: { $trigger: "league" },
  seed_items: [{ $trigger: "espn_event_id" }, "401721447"],
};

beforeEach(() => vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true));
afterEach(async () => {
  await act(async () => root.render(null));
  vi.unstubAllGlobals();
});

it("shows settings bound to the trigger instead of crashing", async () => {
  const onChange = vi.fn();
  await act(async () =>
    root.render(
      <SchemaForm
        schema={schema}
        value={bound}
        onChange={onChange}
        idPrefix="step"
      />,
    ),
  );
  const text = host.textContent ?? "";
  expect(text).toContain("From the trigger's espn_event_id field");
  expect(text).toContain("401721447");
  const field = host.querySelector<HTMLInputElement>(
    'input[aria-label="Trigger field for League"]',
  );
  expect(field?.value).toBe("league");

  // Choosing a fixed value clears the binding so the setting's own control returns.
  const fixed = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "Fixed value",
  )!;
  await act(async () => fixed.click());
  expect(onChange).toHaveBeenCalledWith({ seed_items: bound.seed_items });
});

it("does not reject a binding the run resolves", () => {
  expect(validateSchema(schema, bound)).toEqual({});
  expect(
    validateSchema(schema, {
      league: "womens",
      seed_items: [{ $trigger: "id" }],
    }),
  ).toEqual({ league: "Must be one of mens-college-basketball" });
});

it("keeps a bound item in a choice list when options are toggled", async () => {
  const onChange = vi.fn();
  const choices: ConnectorSchema = {
    type: "object",
    properties: {
      leagues: {
        type: "array",
        items: { type: "string", enum: ["mens", "womens"] },
      },
    },
  };
  await act(async () =>
    root.render(
      <SchemaForm
        schema={choices}
        value={{ leagues: [{ $trigger: "league" }, "mens"] }}
        onChange={onChange}
        idPrefix="step"
      />,
    ),
  );
  expect(host.textContent).toContain("From the trigger's league field");
  expect(host.textContent).toContain("2 selected");
  const womens = host.querySelector<HTMLInputElement>("#step-leagues-womens")!;
  await act(async () => womens.click());
  expect(onChange).toHaveBeenCalledWith({
    leagues: [{ $trigger: "league" }, "mens", "womens"],
  });
});

// A pipeline whose webhook trigger declares the fields a step may read.
const webhookPipeline = {
  id: "def-1",
  project_id: "project-1",
  nodes: [],
  triggers: [
    {
      trigger_type: "webhook",
      config: {
        payload_schema: {
          type: "object",
          properties: {
            espn_event_id: { type: "string" },
            video_id: { type: "string" },
          },
        },
      },
    },
  ],
} as unknown as ManagedPipelineDefinition;
const videoSchema: ConnectorSchema = {
  type: "object",
  properties: { video_id: { type: "string", title: "Game video" } },
};

it("lets a step bind a setting that has no binding yet to the trigger", async () => {
  const onChange = vi.fn();
  await act(async () =>
    root.render(
      <PipelineStepContext.Provider
        value={{ definition: webhookPipeline, nodeKey: "plays" }}
      >
        <SchemaForm
          schema={videoSchema}
          value={{}}
          onChange={onChange}
          idPrefix="step"
        />
      </PipelineStepContext.Provider>,
    ),
  );
  const fromTrigger = [...host.querySelectorAll("button")].find(
    (button) => button.textContent === "From trigger",
  )!;
  await act(async () => fromTrigger.click());
  expect(onChange).toHaveBeenCalledWith({
    video_id: { $trigger: "espn_event_id" },
  });

  await act(async () =>
    root.render(
      <PipelineStepContext.Provider
        value={{ definition: webhookPipeline, nodeKey: "plays" }}
      >
        <SchemaForm
          schema={videoSchema}
          value={{ video_id: { $trigger: "video_id" } }}
          onChange={onChange}
          idPrefix="step"
        />
      </PipelineStepContext.Provider>,
    ),
  );
  const field = host.querySelector<HTMLSelectElement>(
    'select[aria-label="Trigger field for Game video"]',
  );
  expect(field?.value).toBe("video_id");
});

it("offers no trigger choice outside a pipeline step", async () => {
  await act(async () =>
    root.render(
      <SchemaForm
        schema={videoSchema}
        value={{}}
        onChange={vi.fn()}
        idPrefix="connector"
      />,
    ),
  );
  expect(host.textContent).not.toContain("From trigger");
  expect(host.querySelector("#connector-video_id")).not.toBeNull();
});
