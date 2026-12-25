import { describe, expect, it, vi } from "vitest";
import {
  applyEmbeddedNetworkCommand,
  parseEmbeddedNetwork,
} from "./appEmbeddedNetworkPaneConfig";

describe("embedded native network pane", () => {
  it("supports a canvas-only locked map", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [{ kind: "ontology", view: "geographic" }],
      embed_options: { controls: false, lockView: true },
    });

    expect(parsed.source).toEqual({ kind: "ontology", view: "geographic" });
    expect(parsed.lockView).toBe(true);
    expect(Object.values(parsed.visibility)).toEqual(
      expect.arrayContaining([false]),
    );
    expect(Object.values(parsed.visibility).every((value) => !value)).toBe(
      true,
    );
  });

  it("normalizes the legacy nested source shape without falling back to relational", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [
        {
          source: { kind: "ontology" },
          view_mode: "geographic",
          geo_map_mode: "clusters",
        },
      ],
      pane_states: [{ view_mode: "geographic" }],
      embed_options: { controls: false, lockView: true },
    });

    expect(parsed.source).toEqual({ kind: "ontology", view: "geographic" });
    expect(parsed.initialState).toEqual({ geo_map_mode: "clusters" });
  });

  it("forwards colocated map settings into the native pane state", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [
        {
          kind: "ontology",
          view: "geographic",
          geo_map_mode: "clusters",
          geo_show_labels: true,
          geo_show_relationships: true,
          geo_show_imagery: true,
          geo_camera: {
            longitude: -89.5,
            latitude: 43.5,
            zoom: 6,
            pitch: 0,
            bearing: 0,
          },
        },
      ],
    });

    expect(parsed.initialState).toEqual({
      geo_map_mode: "clusters",
      geo_show_labels: true,
      geo_show_relationships: true,
      geo_show_imagery: true,
      geo_camera: {
        longitude: -89.5,
        latitude: 43.5,
        zoom: 6,
        pitch: 0,
        bearing: 0,
      },
    });
  });

  it("lets explicit pane state override colocated and nested settings", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [
        {
          source: {
            kind: "ontology",
            geo_map_mode: "points",
            geo_show_labels: false,
          },
          view_mode: "geographic",
          geo_map_mode: "clusters",
          geo_show_labels: false,
        },
      ],
      pane_states: [{ geo_map_mode: "heat", geo_show_labels: true }],
    });

    expect(parsed.initialState).toEqual({
      geo_map_mode: "heat",
      geo_show_labels: true,
    });
  });

  it("uses a saved pane view when an older ontology source omitted view", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [{ kind: "ontology" }],
      pane_states: [{ view_mode: "geographic" }],
    });

    expect(parsed.source).toEqual({ kind: "ontology", view: "geographic" });
  });

  it.each([
    [
      "nested graph view_mode",
      { graphs: [{ source: { kind: "ontology" }, view_mode: "geographic" }] },
      { kind: "ontology", view: "geographic" },
    ],
    [
      "nested source view_mode",
      { graphs: [{ source: { kind: "ontology", view_mode: "spatial" } }] },
      { kind: "ontology", view: "spatial" },
    ],
    [
      "nested graph view",
      { graphs: [{ source: { kind: "ontology" }, view: "geographic" }] },
      { kind: "ontology", view: "geographic" },
    ],
    [
      "nested mapping source",
      {
        graphs: [
          {
            source: {
              kind: "mapping",
              id: "11111111-1111-4111-8111-111111111111",
              name: "Mapping 1",
            },
          },
        ],
      },
      {
        kind: "mapping",
        id: "11111111-1111-4111-8111-111111111111",
        name: "Mapping 1",
      },
    ],
    [
      "nested publication source",
      {
        graphs: [
          {
            source: {
              kind: "publication",
              id: "22222222-2222-4222-8222-222222222222",
              name: "Publication 1",
            },
          },
        ],
      },
      {
        kind: "publication",
        id: "22222222-2222-4222-8222-222222222222",
        name: "Publication 1",
      },
    ],
  ])("normalizes a %s", (_label, initialData, expected) => {
    expect(parseEmbeddedNetwork(initialData).source).toEqual(expected);
  });

  it.each(["geographic", "spatial"] as const)(
    "normalizes the mistaken %s source kind to an ontology view",
    (view) => {
      const parsed = parseEmbeddedNetwork({ graphs: [{ kind: view }] });

      expect(parsed.source).toEqual({ kind: "ontology", view });
    },
  );

  it("allows a granular control set from an all-hidden baseline", () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [{ kind: "ontology" }],
      embed_options: {
        controls: { all: false, search: true, status: true },
      },
    });

    expect(parsed.visibility).toMatchObject({
      viewSwitcher: false,
      filters: false,
      search: true,
      status: true,
      inspector: false,
    });
  });

  it("folds the nodeSize prop into the pane's restored state", () => {
    expect(
      parseEmbeddedNetwork({ embed_options: { nodeSize: "connections" } })
        .initialState,
    ).toEqual({ node_size: "connections" });
    // The typed prop wins over a pane setting carrying the same question.
    expect(
      parseEmbeddedNetwork({
        graphs: [{ kind: "ontology", node_size: "uniform" }],
        embed_options: { nodeSize: "pagerank" },
      }).initialState,
    ).toEqual({ node_size: "pagerank" });
    // Unset leaves the uniform default; an unknown value is not drawn.
    expect(parseEmbeddedNetwork({}).initialState).toBeNull();
    expect(
      parseEmbeddedNetwork({ embed_options: { nodeSize: "huge" } }).initialState,
    ).toBeNull();
  });

  it("applies nodeSize with every control hidden", () => {
    const parsed = parseEmbeddedNetwork({
      embed_options: { controls: false, nodeSize: "connections" },
    });
    expect(parsed.initialState).toEqual({ node_size: "connections" });
    expect(parsed.visibility.nodeSize).toBe(false);
  });

  it("shows the size toggle with styling unless the app names it", () => {
    const hiddenStyling = parseEmbeddedNetwork({
      embed_options: { controls: { styling: false } },
    });
    expect(hiddenStyling.visibility.nodeSize).toBe(false);
    const onlyToggle = parseEmbeddedNetwork({
      embed_options: { controls: { all: false, nodeSize: true } },
    });
    expect(onlyToggle.visibility).toMatchObject({
      styling: false,
      nodeSize: true,
    });
    const noToggle = parseEmbeddedNetwork({
      embed_options: { controls: { nodeSize: false } },
    });
    expect(noToggle.visibility).toMatchObject({
      styling: true,
      nodeSize: false,
    });
  });

  it("keeps the standard native pane controls by default", () => {
    const parsed = parseEmbeddedNetwork({});

    expect(parsed.source).toEqual({ kind: "ontology" });
    expect(Object.values(parsed.visibility).every(Boolean)).toBe(true);
  });

  it("switches a canvas-only ontology pane directly to map mode", async () => {
    const parsed = parseEmbeddedNetwork({
      embed_options: { controls: false },
    });
    const changeSource = vi.fn();
    const applyCommand = vi.fn();

    await expect(
      applyEmbeddedNetworkCommand({
        rawCommand: { view_mode: "geographic" },
        currentSource: parsed.source,
        changeSource,
        setFiltersOpen: vi.fn(),
        handle: { getState: vi.fn(), applyCommand },
        visibility: parsed.visibility,
        lockView: parsed.lockView,
      }),
    ).resolves.toEqual({ ok: true });
    expect(changeSource).toHaveBeenCalledWith({
      kind: "ontology",
      view: "geographic",
    });
    expect(applyCommand).not.toHaveBeenCalled();
  });

  it("rejects commands that change a locked view", async () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [{ kind: "ontology", view: "geographic" }],
      embed_options: { lockView: true },
    });

    await expect(
      applyEmbeddedNetworkCommand({
        rawCommand: { view_mode: "relational" },
        currentSource: parsed.source,
        changeSource: vi.fn(),
        setFiltersOpen: vi.fn(),
        handle: { getState: vi.fn(), applyCommand: vi.fn() },
        visibility: parsed.visibility,
        lockView: parsed.lockView,
      }),
    ).resolves.toEqual({
      ok: false,
      message: "This embedded network view is locked.",
    });
  });

  it("applies settings when a locked command repeats the configured view", async () => {
    const parsed = parseEmbeddedNetwork({
      graphs: [{ kind: "ontology", view: "geographic" }],
      embed_options: { lockView: true },
    });
    const applyCommand = vi.fn().mockResolvedValue({ ok: true });

    await expect(
      applyEmbeddedNetworkCommand({
        rawCommand: {
          view_mode: "geographic",
          geo_map_mode: "clusters",
          geo_show_labels: false,
          geo_show_imagery: true,
          geo_camera: {
            longitude: -89.5,
            latitude: 43.5,
            zoom: 6,
            pitch: 0,
            bearing: 0,
          },
        },
        currentSource: parsed.source,
        changeSource: vi.fn(),
        setFiltersOpen: vi.fn(),
        handle: { getState: vi.fn(), applyCommand },
        visibility: parsed.visibility,
        lockView: parsed.lockView,
      }),
    ).resolves.toEqual({ ok: true });
    expect(applyCommand).toHaveBeenCalledWith({
      geo_map_mode: "clusters",
      geo_show_labels: false,
      geo_show_imagery: true,
      geo_camera: {
        longitude: -89.5,
        latitude: 43.5,
        zoom: 6,
        pitch: 0,
        bearing: 0,
      },
    });
  });
});
