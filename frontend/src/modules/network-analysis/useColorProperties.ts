import { useEffect, useState } from "react";

import { apiFetch } from "@/api/client";
import { graphLayerParams } from "./networkGraphParams";
import type { GraphLayer, ColorPropertiesResponse, ColorPropertyOption } from "./types";

const NO_OPTIONS: ColorPropertyOption[] = [];

/** The answer, tagged with the project it answers for. Stored together so a
 *  project switch cannot show the previous project's properties for a frame,
 *  and so "loading" is derived from the tag rather than tracked as its own
 *  state that could disagree with it. */
interface ColorPropertiesState {
  projectId: string;
  layer: GraphLayer;
  options: ColorPropertyOption[];
}

/**
 * The properties this project can be coloured by, from the server's capability
 * endpoint.
 *
 * The list is never hardcoded: which properties exist, which are categorical,
 * and which carry too many distinct values to be a colour encoding are all
 * facts about the project's ontology, and the only place that knows them is the
 * server that would have to pack them.
 *
 * A failure here degrades to an empty list rather than an error banner. Type
 * and Cluster need no capability at all -- they read arrays every artifact
 * already carries -- so a pane whose capability call failed still colours,
 * still switches, and simply offers no properties.
 */
export function useColorProperties(projectId: string | null, layer: GraphLayer = "world"): {
  options: ColorPropertyOption[];
  loading: boolean;
} {
  const [state, setState] = useState<ColorPropertiesState | null>(null);

  useEffect(() => {
    if (!projectId) return;
    const controller = new AbortController();
    void (async () => {
      let options: ColorPropertyOption[] = NO_OPTIONS;
      try {
        const data = await apiFetch<ColorPropertiesResponse>(
          `/network/color-properties?${graphLayerParams(projectId, layer)}`,
          { signal: controller.signal },
        );
        if (Array.isArray(data.properties)) options = data.properties;
      } catch {
        // A project whose server cannot answer offers no properties. Type and
        // Cluster still work, so there is nothing to report to the operator.
      }
      if (controller.signal.aborted) return;
      setState({ projectId, layer, options });
    })();
    return () => controller.abort();
  }, [projectId, layer]);

  const settled = state !== null && state.projectId === projectId && state.layer === layer;
  return {
    options: settled ? state.options : NO_OPTIONS,
    loading: projectId !== null && !settled,
  };
}
