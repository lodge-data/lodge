import { describe, expect, it } from "vitest";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeSpec,
  ManagedPipelineNodeTypeDefinition,
} from "@/modules/pipelines/api";
import {
  connectorDatatableBindingFields,
  reconcileConnectorBindingSelections,
} from "@/modules/pipelines/connectorBindingFields";
import {
  addPipelineCanvasEdge,
  appendPipelineRegistryNode,
  eligibleUpstreamNodes,
  removePipelineCanvasEdge,
  removePipelineNodeAndEdges,
  runAfterKeysFromPipelineNode,
  setPipelineNodeRunAfterKeys,
  setPipelineNodeUpstreamKeys,
  uniquePipelineNodeKey,
  updateConnectorPipelineNode,
  upstreamKeysFromPipelineNode,
} from "@/modules/pipelines/pipelineDefinitionMutations";

const baseDefinition: ManagedPipelineDefinition = {
  id: "def-1",
  project_id: "project-1",
  name: "Contacts pipeline",
  description: null,
  status: "active",
  active_version: 1,
  owner_id: null,
  retry_policy: {},
  freshness_policy: {},
  created_by: null,
  updated_by: null,
  created_at: "2026-05-18T00:00:00Z",
  updated_at: "2026-05-18T00:00:00Z",
  archived_at: null,
  triggers: [],
  nodes: [
    {
      id: "node-sync",
      definition_id: "def-1",
      project_id: "project-1",
      node_key: "sync_connector",
      node_type: "connector_sync",
      display_name: "Sync contacts",
      config: { connector_id: "connector-1" },
      dependencies: [],
      position: {},
      enabled: true,
      created_at: "2026-05-18T00:00:00Z",
      updated_at: "2026-05-18T00:00:00Z",
    },
    {
      id: "node-transform",
      definition_id: "def-1",
      project_id: "project-1",
      node_key: "run_geocode",
      node_type: "transform_run",
      display_name: "Geocode people",
      config: { transform_id: "transform-1" },
      dependencies: [{ node_key: "sync_connector" }],
      position: {},
      enabled: true,
      created_at: "2026-05-18T00:00:00Z",
      updated_at: "2026-05-18T00:00:00Z",
    },
  ],
};

const firecrawlNodeType: ManagedPipelineNodeTypeDefinition = {
  key: "connector:firecrawl",
  node_type: "connector_sync",
  category: "connector",
  label: "Firecrawl",
  description: "Search and crawl web evidence.",
  icon: "flame",
  color: "orange",
  draft_config_schema: {},
  executable_required_config: ["connector_id"],
  optional_config: [
    "connector_type",
    "connector_config",
    "dispatch_mode",
    "input_bindings",
    "upstream_node_keys",
  ],
  default_config: {
    connector_type: "firecrawl",
    dispatch_mode: "pipeline",
  },
  input_ports: [],
  output_ports: [],
  emitted_events: ["datatable.materialized", "document.materialized"],
  materialized_asset_kinds: ["datatable", "document"],
  runtime_handler: "connector_sync",
  concrete_type: "firecrawl",
  provider_status: null,
};

const pythonNodeType: ManagedPipelineNodeTypeDefinition = {
  key: "transform:python",
  node_type: "transform_run",
  category: "transform",
  label: "Python",
  description: "Run Python against upstream Lodge assets.",
  icon: "code",
  color: "violet",
  draft_config_schema: {},
  executable_required_config: ["transform_id"],
  optional_config: [
    "operation_kind",
    "transform_kind",
    "published_only",
    "upstream_node_keys",
  ],
  default_config: {
    operation_kind: "code",
    transform_kind: "python",
  },
  input_ports: [],
  output_ports: [],
  emitted_events: ["datatable.materialized"],
  materialized_asset_kinds: ["datatable"],
  runtime_handler: "transform_run",
  concrete_type: "python:code",
  provider_status: null,
};

const sqlNodeType: ManagedPipelineNodeTypeDefinition = {
  key: "transform:sql",
  node_type: "transform_run",
  category: "transform",
  label: "SQL",
  description: "Run SQL against upstream Lodge assets.",
  icon: "database",
  color: "fuchsia",
  draft_config_schema: {},
  executable_required_config: ["transform_id"],
  optional_config: ["operation_kind", "transform_kind", "published_only"],
  default_config: {
    operation_kind: "code",
    transform_kind: "sql",
  },
  input_ports: [],
  output_ports: [],
  emitted_events: ["datatable.materialized"],
  materialized_asset_kinds: ["datatable"],
  runtime_handler: "transform_run",
  concrete_type: "sql:code",
  provider_status: null,
};

function definitionWithSpecs(
  specs: ManagedPipelineNodeSpec[],
  base: ManagedPipelineDefinition = baseDefinition,
): ManagedPipelineDefinition {
  return {
    ...base,
    nodes: specs.map((node, index) => ({
      id: `node-${index}`,
      definition_id: base.id,
      project_id: base.project_id,
      created_at: "2026-05-18T00:00:00Z",
      updated_at: "2026-05-18T00:00:00Z",
      display_name: node.display_name ?? node.node_key,
      config: node.config ?? {},
      dependencies: node.dependencies ?? [],
      position: node.position ?? {},
      enabled: node.enabled ?? true,
      node_key: node.node_key,
      node_type: node.node_type,
    })),
  };
}

function withNodeConfig(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  configPatch: Record<string, unknown>,
): ManagedPipelineDefinition {
  return {
    ...definition,
    nodes: definition.nodes.map((node) =>
      node.node_key === nodeKey
        ? { ...node, config: { ...node.config, ...configPatch }, enabled: true }
        : node,
    ),
  };
}

describe("pipelineDefinitionMutations", () => {
  it("allocates unique node keys within the managed pipeline limit", () => {
    expect(uniquePipelineNodeKey("Resolve People", ["resolve_people"])).toBe(
      "resolve_people_2",
    );
  });

  it("creates draft nodes from the backend node registry contract", () => {
    const nodeType: ManagedPipelineNodeTypeDefinition = {
      key: "connector:firecrawl",
      node_type: "connector_sync",
      category: "connector",
      label: "Firecrawl",
      description: "Search and crawl web evidence.",
      icon: "plug",
      color: "sky",
      draft_config_schema: {},
      executable_required_config: ["connector_id"],
      optional_config: ["connector_type", "dispatch_mode"],
      default_config: {
        connector_type: "firecrawl",
        dispatch_mode: "pipeline",
      },
      input_ports: [],
      output_ports: [],
      emitted_events: [
        "datatable.materialized",
        "document.chunks.materialized",
      ],
      materialized_asset_kinds: ["datatable", "document"],
      runtime_handler: "connector_sync",
      concrete_type: "firecrawl",
      provider_status: null,
    };

    const nodes = appendPipelineRegistryNode(baseDefinition, nodeType, {
      position: { x: 123, y: 456 },
    });
    const added = nodes[nodes.length - 1];

    expect(added).toMatchObject({
      node_key: "sync_firecrawl",
      node_type: "connector_sync",
      display_name: "Firecrawl",
      config: {
        connector_type: "firecrawl",
        dispatch_mode: "pipeline",
      },
      dependencies: [],
      enabled: false,
      position: { x: 123, y: 456 },
    });
  });

  it("honors explicit canvas placement without auto-wiring typed nodes", () => {
    const connectorNodes = appendPipelineRegistryNode(
      baseDefinition,
      firecrawlNodeType,
      {
        position: { x: 111, y: 222 },
      },
    );
    const transformNodes = appendPipelineRegistryNode(
      baseDefinition,
      pythonNodeType,
      {
        position: { x: 333, y: 444 },
      },
    );

    for (const nodes of [connectorNodes, transformNodes]) {
      const added = nodes[nodes.length - 1];
      expect(added.dependencies).toEqual([]);
    }

    expect(connectorNodes[connectorNodes.length - 1].position).toEqual({
      x: 111,
      y: 222,
    });
    expect(transformNodes[transformNodes.length - 1].position).toEqual({
      x: 333,
      y: 444,
    });
  });

  it("treats config-only upstream keys as real graph edges", () => {
    const configOnlyDefinition: ManagedPipelineDefinition = {
      ...baseDefinition,
      nodes: baseDefinition.nodes.map((node) =>
        node.node_key === "run_geocode"
          ? {
              ...node,
              config: {
                transform_id: "transform-1",
                upstream_node_keys: ["sync_connector"],
              },
              dependencies: [],
            }
          : node,
      ),
    };

    const syncNode = configOnlyDefinition.nodes.find(
      (node) => node.node_key === "sync_connector",
    )!;
    expect(
      eligibleUpstreamNodes(configOnlyDefinition, syncNode).map(
        (node) => node.node_key,
      ),
    ).not.toContain("run_geocode");
    expect(() =>
      setPipelineNodeUpstreamKeys(configOnlyDefinition, "sync_connector", [
        "run_geocode",
      ]),
    ).toThrow("cycle");
  });

  it("appends raw code transform shells with their runtime kind", () => {
    const nodes = appendPipelineRegistryNode(baseDefinition, sqlNodeType, {
      position: { x: 123, y: 456 },
    });

    const added = nodes[nodes.length - 1];
    expect(added).toMatchObject({
      node_type: "transform_run",
      display_name: "SQL",
      config: {
        operation_kind: "code",
        transform_kind: "sql",
      },
      dependencies: [],
      enabled: false,
      position: { x: 123, y: 456 },
    });
  });

  it("reads and updates upstream lists consistently for inspector suggestions", () => {
    const withMultiUpstream = addPipelineCanvasEdge(
      {
        ...baseDefinition,
        nodes: [
          ...baseDefinition.nodes,
          {
            ...baseDefinition.nodes[1],
            id: "node-agent",
            node_key: "run_agent",
            display_name: "Resolve evidence",
            config: { transform_id: "transform-agent" },
            dependencies: [],
          },
        ],
      },
      "sync_connector",
      "run_agent",
    );
    const withSecondUpstreamDefinition: ManagedPipelineDefinition = {
      ...baseDefinition,
      nodes: withMultiUpstream.map((node, index) => ({
        id: `node-${index}`,
        definition_id: "def-1",
        project_id: "project-1",
        created_at: "2026-05-18T00:00:00Z",
        updated_at: "2026-05-18T00:00:00Z",
        display_name: node.display_name ?? node.node_key,
        config: node.config ?? {},
        dependencies: node.dependencies ?? [],
        position: node.position ?? {},
        enabled: node.enabled ?? true,
        node_key: node.node_key,
        node_type: node.node_type,
      })),
    };
    const updated = setPipelineNodeUpstreamKeys(
      withSecondUpstreamDefinition,
      "run_agent",
      ["sync_connector", "run_geocode"],
    );
    const agent = updated.find((node) => node.node_key === "run_agent")!;

    expect(agent.config?.upstream_node_keys).toEqual([
      "sync_connector",
      "run_geocode",
    ]);
    expect(upstreamKeysFromPipelineNode(agent)).toEqual([
      "sync_connector",
      "run_geocode",
    ]);
    expect(agent.dependencies).toEqual([
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
      {
        node_key: "run_geocode",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
  });

  it("keeps run-order prerequisites separate from data inputs", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "agent_task",
        node_type: "agent_run",
        config: {},
        dependencies: [],
        position: {},
        enabled: true,
      },
      {
        node_key: "draft_message",
        node_type: "function_run",
        config: { upstream_node_key: "agent_task" },
        dependencies: [{ node_key: "agent_task" }],
        position: {},
        enabled: true,
      },
      {
        node_key: "send_message",
        node_type: "notification",
        config: { upstream_node_key: "agent_task" },
        dependencies: [
          { node_key: "agent_task" },
          { node_key: "draft_message" },
        ],
        position: {},
        enabled: true,
      },
    ]);
    const sendNode = definition.nodes.find(
      (node) => node.node_key === "send_message",
    )!;

    expect(upstreamKeysFromPipelineNode(sendNode)).toEqual(["agent_task"]);
    expect(runAfterKeysFromPipelineNode(sendNode)).toEqual(["draft_message"]);

    const updated = setPipelineNodeUpstreamKeys(definition, "send_message", [
      "draft_message",
    ]);
    const updatedSend = updated.find(
      (node) => node.node_key === "send_message",
    )!;
    expect(updatedSend.config?.upstream_node_key).toBe("draft_message");
    expect(updatedSend.dependencies?.map((dep) => dep.node_key)).toEqual([
      "draft_message",
    ]);
  });

  it("configures wait-only run order without changing the data input", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "agent_task",
        node_type: "agent_run",
        config: {},
        dependencies: [],
        position: {},
        enabled: true,
      },
      {
        node_key: "draft_links",
        node_type: "function_run",
        config: { upstream_node_key: "agent_task" },
        dependencies: [{ node_key: "agent_task" }],
        position: {},
        enabled: true,
      },
      {
        node_key: "send_message",
        node_type: "notification",
        config: { upstream_node_key: "agent_task" },
        dependencies: [{ node_key: "agent_task" }],
        position: {},
        enabled: true,
      },
    ]);

    const updated = setPipelineNodeRunAfterKeys(definition, "send_message", [
      "draft_links",
    ]);
    const send = updated.find((node) => node.node_key === "send_message")!;
    expect(send.config?.upstream_node_key).toBe("agent_task");
    expect(send.dependencies?.map((dep) => dep.node_key)).toEqual([
      "agent_task",
      "draft_links",
    ]);
    expect(upstreamKeysFromPipelineNode(send)).toEqual(["agent_task"]);
    expect(runAfterKeysFromPipelineNode(send)).toEqual(["draft_links"]);
  });

  it("writes connector runtime bindings per selected upstream", () => {
    const shellDefinition = withNodeConfig(
      definitionWithSpecs(
        appendPipelineRegistryNode(baseDefinition, firecrawlNodeType),
      ),
      "sync_firecrawl",
      { connector_id: "connector-2" },
    );
    const nodes = updateConnectorPipelineNode(
      shellDefinition,
      "sync_firecrawl",
      {
        displayName: "Firecrawl",
        enabled: true,
        upstreamNodeKeys: ["run_geocode", "sync_connector"],
        datatableBindings: [
          { upstreamNodeKey: "run_geocode", configField: "seed_datatable_id" },
        ],
        connectorConfig: { operation: "search", seed_mode: "datatable" },
      },
    );

    const added = nodes[nodes.length - 1];
    expect(added.node_type).toBe("connector_sync");
    expect(added.config).toMatchObject({
      connector_id: "connector-2",
      connector_type: "firecrawl",
      dispatch_mode: "pipeline",
      connector_config: { operation: "search", seed_mode: "datatable" },
      upstream_node_keys: ["run_geocode", "sync_connector"],
      input_bindings: [
        {
          upstream_node_key: "run_geocode",
          asset_kind: "datatable",
          config_field: "seed_datatable_id",
        },
      ],
    });
    expect(added.dependencies).toEqual([
      {
        node_key: "run_geocode",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
  });

  it("rejects duplicate connector runtime binding fields", () => {
    const shellDefinition = definitionWithSpecs(
      appendPipelineRegistryNode(baseDefinition, firecrawlNodeType),
    );
    expect(() =>
      updateConnectorPipelineNode(shellDefinition, "sync_firecrawl", {
        displayName: "Firecrawl",
        enabled: true,
        upstreamNodeKeys: ["run_geocode", "sync_connector"],
        datatableBindings: [
          { upstreamNodeKey: "run_geocode", configField: "seed_datatable_id" },
          {
            upstreamNodeKey: "sync_connector",
            configField: "seed_datatable_id",
          },
        ],
      }),
    ).toThrow("one upstream DataTable");
  });

  it("adds canvas-drawn connector edges as wait-only fan-in dependencies", () => {
    const nodes = addPipelineCanvasEdge(
      baseDefinition,
      "sync_connector",
      "run_geocode",
    );

    const updated = nodes.find((node) => node.node_key === "run_geocode")!;
    expect(updated.config).toMatchObject({
      transform_id: "transform-1",
      upstream_node_keys: ["sync_connector"],
    });
    expect(updated.config?.upstream_node_key).toBeUndefined();
    expect(updated.dependencies).toEqual([
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);

    const withConnectorFanIn = addPipelineCanvasEdge(
      {
        ...baseDefinition,
        nodes: [
          ...baseDefinition.nodes,
          {
            ...baseDefinition.nodes[0],
            id: "node-icloud",
            node_key: "sync_icloud_contacts",
            display_name: "Sync iCloud Contacts",
            config: {
              connector_id: "connector-icloud",
              dispatch_mode: "pipeline",
            },
            dependencies: [],
          },
        ],
      },
      "sync_connector",
      "sync_icloud_contacts",
    );
    const connector = withConnectorFanIn.find(
      (node) => node.node_key === "sync_icloud_contacts",
    )!;
    expect(connector.config).toMatchObject({
      connector_id: "connector-icloud",
      dispatch_mode: "pipeline",
      upstream_node_keys: ["sync_connector"],
    });
    expect(connector.dependencies).toEqual([
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
  });

  it("adds a second canvas edge into a single-input node as run order", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "agent_task",
        node_type: "agent_run",
        config: {},
        dependencies: [],
        position: {},
        enabled: true,
      },
      {
        node_key: "draft_links",
        node_type: "function_run",
        config: { upstream_node_key: "agent_task" },
        dependencies: [{ node_key: "agent_task" }],
        position: {},
        enabled: true,
      },
      {
        node_key: "send_message",
        node_type: "notification",
        config: { upstream_node_key: "agent_task" },
        dependencies: [{ node_key: "agent_task" }],
        position: {},
        enabled: true,
      },
    ]);

    const nodes = addPipelineCanvasEdge(
      definition,
      "draft_links",
      "send_message",
    );
    const send = nodes.find((node) => node.node_key === "send_message")!;
    expect(send.config?.upstream_node_key).toBe("agent_task");
    expect(send.dependencies?.map((dep) => dep.node_key)).toEqual([
      "agent_task",
      "draft_links",
    ]);
  });

  it("auto-binds canvas connector edges when the target has one DataTable input field", () => {
    const firecrawlWithInput: ManagedPipelineNodeTypeDefinition = {
      ...firecrawlNodeType,
      draft_config_schema: {
        type: "object",
        properties: {
          config: {
            type: "object",
            properties: {
              seed_datatable_id: {
                type: "string",
                title: "Seed DataTable ID",
                description: "UUID of an existing Lodge DataTable.",
              },
            },
          },
        },
      },
    };
    const shellDefinition = withNodeConfig(
      definitionWithSpecs(
        appendPipelineRegistryNode(baseDefinition, firecrawlNodeType),
      ),
      "sync_firecrawl",
      { connector_id: "connector-2" },
    );

    const nodes = addPipelineCanvasEdge(
      shellDefinition,
      "run_geocode",
      "sync_firecrawl",
      { nodeTypes: [firecrawlWithInput] },
    );
    const connector = nodes.find((node) => node.node_key === "sync_firecrawl")!;

    expect(connector.config).toMatchObject({
      upstream_node_keys: ["run_geocode"],
      input_bindings: [
        {
          upstream_node_key: "run_geocode",
          asset_kind: "datatable",
          config_field: "seed_datatable_id",
        },
      ],
    });
  });

  it("removes canvas-drawn edges from dependencies and runtime bindings", () => {
    const shellDefinition = withNodeConfig(
      definitionWithSpecs(
        appendPipelineRegistryNode(baseDefinition, firecrawlNodeType),
      ),
      "sync_firecrawl",
      { connector_id: "connector-2" },
    );
    const withEdge = updateConnectorPipelineNode(
      shellDefinition,
      "sync_firecrawl",
      {
        displayName: "Firecrawl",
        enabled: true,
        upstreamNodeKeys: ["run_geocode"],
        datatableBindings: [
          { upstreamNodeKey: "run_geocode", configField: "seed_datatable_id" },
        ],
      },
    );
    const definition = definitionWithSpecs(withEdge);

    const removed = removePipelineCanvasEdge(
      definition,
      "run_geocode",
      "sync_firecrawl",
    );
    const connector = removed.find(
      (node) => node.node_key === "sync_firecrawl",
    )!;

    expect(connector.dependencies).toEqual([]);
    expect(connector.config?.upstream_node_keys).toBeUndefined();
    expect(connector.config?.input_bindings).toBeUndefined();
  });

  it("removes a node and cleans downstream wiring in one step", () => {
    const shellDefinition = withNodeConfig(
      definitionWithSpecs(
        appendPipelineRegistryNode(baseDefinition, firecrawlNodeType),
      ),
      "sync_firecrawl",
      { connector_id: "connector-2" },
    );
    const downstreamConnectorNodes = updateConnectorPipelineNode(
      shellDefinition,
      "sync_firecrawl",
      {
        displayName: "Firecrawl",
        enabled: true,
        upstreamNodeKeys: ["run_geocode", "sync_connector"],
        datatableBindings: [
          { upstreamNodeKey: "run_geocode", configField: "seed_datatable_id" },
        ],
      },
    );
    const definition = definitionWithSpecs(downstreamConnectorNodes);

    const nodes = removePipelineNodeAndEdges(definition, "run_geocode");
    expect(nodes.some((node) => node.node_key === "run_geocode")).toBe(false);
    const connector = nodes.find((node) => node.node_key === "sync_firecrawl")!;
    expect(connector.dependencies).toEqual([
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
    expect(connector.config?.upstream_node_keys).toEqual(["sync_connector"]);
    expect(connector.config?.input_bindings).toBeUndefined();
  });

  it("drops retired ontology and resolution nodes from mutation payloads", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "sync_connector",
        node_type: "connector_sync",
        display_name: "Sync contacts",
        config: { connector_id: "connector-1" },
      },
      {
        node_key: "entity_resolution_entity",
        node_type: "entity_resolution_run",
        display_name: "Old resolution step",
        config: { entity_type_name: "person" },
      },
      {
        node_key: "run_geocode",
        node_type: "transform_run",
        display_name: "Geocode people",
        config: {
          transform_id: "transform-1",
          upstream_node_keys: ["sync_connector"],
        },
        dependencies: [
          { node_key: "sync_connector" },
          { node_key: "entity_resolution_entity" },
        ],
      },
    ]);

    const nodes = removePipelineNodeAndEdges(definition, "sync_connector");

    expect(nodes.map((node) => node.node_key)).toEqual(["run_geocode"]);
    expect(nodes[0].dependencies).toEqual([]);
    expect(nodes[0].config?.upstream_node_keys).toBeUndefined();
  });

  it("updates connector node config, fan-in dependencies, and runtime bindings", () => {
    const definition: ManagedPipelineDefinition = {
      ...baseDefinition,
      nodes: [
        ...baseDefinition.nodes,
        {
          ...baseDefinition.nodes[1],
          id: "node-evidence",
          node_key: "evidence_table",
          display_name: "Evidence table",
          dependencies: [],
          config: { transform_id: "transform-evidence" },
        },
      ],
    };
    const nodes = updateConnectorPipelineNode(definition, "sync_connector", {
      displayName: "Sync selected contacts",
      enabled: false,
      upstreamNodeKeys: ["evidence_table"],
      datatableBindings: [
        { upstreamNodeKey: "evidence_table", configField: "seed_datatable_id" },
      ],
    });

    const connector = nodes.find((node) => node.node_key === "sync_connector")!;
    expect(connector.display_name).toBe("Sync selected contacts");
    expect(connector.enabled).toBe(false);
    expect(connector.dependencies).toEqual([
      {
        node_key: "evidence_table",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
    expect(connector.config).toMatchObject({
      connector_id: "connector-1",
      upstream_node_keys: ["evidence_table"],
      input_bindings: [
        {
          upstream_node_key: "evidence_table",
          asset_kind: "datatable",
          config_field: "seed_datatable_id",
        },
      ],
    });
  });

  it("derives and defaults connector DataTable binding fields from schema", () => {
    const fields = connectorDatatableBindingFields({
      connector_type: "firecrawl",
      display_name: "Firecrawl",
      documentation_url: null,
      supports_oauth: false,
      oauth_provider_key: null,
      features: {},
      handler_categories: [],
      credentials_schema: { type: "object", properties: {} },
      config_schema: {
        type: "object",
        required: ["operation", "seed_mode"],
        properties: {
          operation: { type: "string", title: "Operation" },
          seed_datatable_id: {
            type: "string",
            title: "Seed DataTable ID",
            description: "UUID of an existing Lodge DataTable.",
          },
          output_table_name: { type: "string", title: "Output table" },
        },
      },
    });

    expect(fields.map((field) => field.key)).toEqual(["seed_datatable_id"]);
    expect(
      reconcileConnectorBindingSelections(
        ["run_geocode", "sync_connector"],
        {},
        fields,
      ),
    ).toEqual({
      run_geocode: "seed_datatable_id",
      sync_connector: "",
    });
  });

  it("keeps unconfigured connector shells disabled when wiring upstream data", () => {
    const definition: ManagedPipelineDefinition = {
      ...baseDefinition,
      nodes: [
        baseDefinition.nodes[0],
        {
          id: "node-shell",
          definition_id: "def-1",
          project_id: "project-1",
          node_key: "sync_configure_connector_2",
          node_type: "connector_sync",
          display_name: "Configure connector",
          config: {},
          dependencies: [],
          position: {},
          enabled: true,
          created_at: "2026-05-18T00:00:00Z",
          updated_at: "2026-05-18T00:00:00Z",
        },
      ],
    };

    const nodes = addPipelineCanvasEdge(
      definition,
      "sync_connector",
      "sync_configure_connector_2",
    );

    const shell = nodes.find(
      (node) => node.node_key === "sync_configure_connector_2",
    )!;
    expect(shell.enabled).toBe(false);
    expect(shell.config).toMatchObject({
      upstream_node_keys: ["sync_connector"],
    });
    expect(shell.dependencies).toEqual([
      {
        node_key: "sync_connector",
        required: true,
        on_failure: "stop_downstream",
        include_upstream: false,
      },
    ]);
  });
});

describe("removePipelineNodeAndEdges upstream shape", () => {
  it("removes only the selected node and clears downstream references", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "query_campaigns",
        node_type: "ontology_query",
        config: {},
        dependencies: [],
        position: {},
        enabled: true,
      },
      {
        node_key: "draft_message",
        node_type: "function_run",
        config: {
          operation_type_id: "00000000-0000-4000-8000-000000000001",
          upstream_node_key: "query_campaigns",
        },
        dependencies: [{ node_key: "query_campaigns" }],
        position: {},
        enabled: true,
      },
      {
        node_key: "report_draft",
        node_type: "notification",
        config: { upstream_node_key: "draft_message" },
        dependencies: [{ node_key: "draft_message" }],
        position: {},
        enabled: true,
      },
    ]);

    const specs = removePipelineNodeAndEdges(definition, "draft_message");

    expect(specs.map((spec) => spec.node_key)).toEqual([
      "query_campaigns",
      "report_draft",
    ]);
    expect(
      specs.find((spec) => spec.node_key === "report_draft")?.config,
    ).toEqual({});
  });

  it("never writes plural upstream keys onto singular-only nodes", () => {
    const definition = definitionWithSpecs([
      {
        node_key: "query",
        node_type: "ontology_query",
        config: {},
        dependencies: [],
        position: {},
        enabled: true,
      },
      {
        node_key: "notify",
        node_type: "notification",
        config: { destination: "in_app", upstream_node_key: "query" },
        dependencies: [
          {
            node_key: "query",
            required: true,
            on_failure: "stop_downstream",
            include_upstream: false,
          },
        ],
        position: {},
        enabled: true,
      },
      {
        node_key: "doomed",
        node_type: "function_run",
        config: { function_id: "00000000-0000-4000-8000-000000000001" },
        dependencies: [],
        position: {},
        enabled: true,
      },
    ]);
    const specs = removePipelineNodeAndEdges(definition, "doomed");
    const notify = specs.find((spec) => spec.node_key === "notify")!;
    expect(notify.config.upstream_node_key).toBe("query");
    expect("upstream_node_keys" in notify.config).toBe(false);
  });
});
