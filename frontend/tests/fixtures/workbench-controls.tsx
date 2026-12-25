import { createRoot } from "react-dom/client";
import { useEffect, useRef, useState } from "react";
import {
  Group,
  Panel,
  type PanelImperativeHandle,
} from "react-resizable-panels";
import { BenchmarkFields } from "../../src/modules/admin/dataAccess/BenchmarkFields";
import { newBenchmark } from "../../src/modules/admin/dataAccess/benchmarkTypes";
import { FieldSuggestions } from "../../src/modules/admin/dataAccess/fieldSuggestions";
import { ConnectionManager } from "../../src/modules/admin/connectors/connectorSetup/ConnectionManager";
import { ConfirmProvider } from "../../src/providers/ConfirmProvider";
import { setApiFetchTransport } from "../../src/api/client";
import type { Options } from "../../src/modules/admin/dataAccess/api";
import { PipelineCanvas } from "../../src/modules/pipelines/PipelineCanvas";
import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
} from "../../src/modules/pipelines/api";
import {
  useAgentPanelControl,
  useEmptyChatFallback,
  useWorkspacePanelAutoSize,
} from "../../src/modules/research-agent/useResearchViewDomEffects";
import { useWorkflowTriggerCanvasMutations } from "../../src/modules/research-agent/workspaces/useWorkflowTriggerCanvasMutations";
import "../../src/index.css";
import "@xyflow/react/dist/style.css";

const proof = {
  requests: [] as { path: string; body: unknown }[],
  selectedTrigger: "",
};
(window as unknown as { verification: typeof proof }).verification = proof;
const spec = {
  connector_type: "http_dataset",
  display_name: "HTTP Dataset",
  supports_oauth: false,
  config_schema: { type: "object", properties: {} },
  credentials_schema: {
    type: "object",
    properties: {
      api_key: {
        type: "string",
        title: "API key or token",
        format: "password",
      },
    },
  },
};
const account = {
  id: "account",
  connector_type: "http_dataset",
  display_name: "Research account",
  status: "active",
  is_owner: true,
  resource_config: {},
  audience: "personal",
  allowed_actions: ["read"],
  project_ids: [],
  background_enabled: false,
};
setApiFetchTransport(async (path, init) => {
  proof.requests.push({
    path,
    body: init.body ? JSON.parse(String(init.body)) : null,
  });
  if (
    path === "/admin/pipelines/definitions/definition" &&
    init.method === "PATCH"
  ) {
    const body = JSON.parse(String(init.body));
    return Response.json({
      ...fixtureDefinition,
      triggers: body.triggers.map(
        (spec: Record<string, unknown>, index: number) => ({
          ...triggers[index],
          ...spec,
        }),
      ),
    });
  }
  if (path.includes("/outputs/1/download"))
    return Response.json([
      { team: "Home", score: 42 },
      { team: "Away", score: 39 },
    ]);
  if (path.includes("/sources?")) {
    const query = new URLSearchParams(path.split("?")[1]).get("q") ?? "";
    return Response.json({
      sources: "Scores".toLowerCase().includes(query.toLowerCase())
        ? [{ id: "scores", name: "Scores" }]
        : [],
      total: 1,
      offset: 0,
    });
  }
  if (path === "/connectors/types") return Response.json([spec]);
  if (path.includes("/credentials"))
    return Response.json(
      init.method === "POST"
        ? { connection_test: { ok: true, tested: true } }
        : {
            connector_id: "account",
            connector_type: "http_dataset",
            sign_in: "fields",
            can_edit: true,
            saved: ["api_key"],
            unreadable: false,
            auth_settings: {},
          },
    );
  if (path.includes("/connectors/accounts"))
    return Response.json({
      accounts: [account],
      policy: {
        allow_personal: true,
        allow_sharing: true,
        allow_writes: false,
        allow_background: false,
      },
      can_share_tenant: false,
      supported_actions: { http_dataset: ["read"] },
    });
  return Response.json({});
});
const fields = {
  properties: [
    { id: "score", name: "Score", values: [] },
    { id: "athlete_id", name: "Athlete identifier", values: [] },
    { id: "team", name: "Team", values: ["Home", "Away"] },
  ],
  record_types: [{ id: "athlete", name: "Athlete" }],
  relationships: [],
};
const options: Options = {
  users: [],
  groups: [],
  roles: [],
  guests: [],
  service_accounts: [],
  identity_namespaces: [],
  asset_kinds: [
    { id: "datatable", name: "Data Table" },
    { id: "entity", name: "Entity" },
  ],
  capabilities: [],
  field_options: fields,
};
const projectId = "project";
const emptyMap = new Map();
const empty = [];
const ignore = () => {};
const nodes = Array.from(
  { length: new URLSearchParams(location.search).get("roots") === "1" ? 1 : 8 },
  (_, i) => ({
    id: `id-${i}`,
    node_key: `ingest-${i}`,
    project_id: projectId,
    definition_id: "definition",
    node_type: "connector_sync",
    config: { connector_id: `source-${i}` },
    dependencies: [],
    position: {},
    display_name: `Ingest ${i}`,
    enabled: true,
  }),
) as unknown as ManagedPipelineNodeRead[];
const table = {
  asset_kind: "datatable",
  asset_id: "table",
  display_name: "Delivered scores",
  row_count: 2,
};
const graphNodes = new Map([
  [
    "ingest-0",
    {
      node_key: "ingest-0",
      declared_output: { asset_kind: "datatable", asset_id: "table" },
      last_run: {
        run_id: "producing-run",
        output_assets: [
          { asset_kind: "ingestion_job", asset_id: "job" },
          table,
        ],
      },
    },
  ],
]);
const runNodes = new Map([
  [
    "ingest-0",
    {
      id: "node-run",
      run_id: "withheld-run",
      node_key: "ingest-0",
      output_assets: [],
      counts: {},
      status: "succeeded",
    },
  ],
]);
const triggers = [
  ...nodes.flatMap((_, i) =>
    ["connector_completion", "interval"].map((type) => ({
      id: `${type}-${i}`,
      project_id: projectId,
      definition_id: "definition",
      trigger_key: `${type}-${i}`,
      display_name: `${type} ${i}`,
      trigger_type: type,
      enabled: type !== "interval",
      config: { connector_id: `source-${i}` },
    })),
  ),
  {
    id: "manual",
    project_id: projectId,
    definition_id: "definition",
    trigger_key: "manual",
    trigger_type: "manual",
    display_name: "Run all",
    config: {},
    enabled: true,
  },
] as ManagedPipelineTriggerRead[];

const fixtureDefinition = {
  id: "definition",
  project_id: projectId,
  name: "Pipeline",
  nodes,
  triggers,
} as unknown as ManagedPipelineDefinition;
function Workflow() {
  const [definition, setDefinition] = useState(fixtureDefinition);
  const { moveTriggerNode } = useWorkflowTriggerCanvasMutations({
    definition,
    definitionId: "definition",
    onDefinitionUpdated: setDefinition,
  });
  const [ready, setReady] = useState(false);
  const [chatCollapsed, setChatCollapsed] = useState(true);
  const groupRef = useRef<HTMLDivElement>(null);
  const chatPanelRef = useRef<PanelImperativeHandle>(null);
  const workspacePanelRef = useRef<PanelImperativeHandle>(null);
  const directWorkspaceLaunchRef = useRef(true);
  const { openAgentPanel } = useAgentPanelControl({
    chatPanelRef,
    directWorkspaceLaunchRef,
    tabsOpen: ready,
  });
  useWorkspacePanelAutoSize({
    chatPanelRef,
    chatCollapsed,
    groupRef,
    workspacePanelRef,
    tabsOpen: true,
    pickerOpen: false,
  });
  useEmptyChatFallback({
    tabsOpen: ready,
    pickerOpen: false,
    chatCollapsed,
    workspacePending: !ready,
    loadingConversation: !ready,
    openAgentPanel,
  });
  useEffect(() => {
    const timer = setTimeout(() => setReady(true), 1000);
    return () => clearTimeout(timer);
  }, []);
  return (
    <Group orientation="horizontal" elementRef={groupRef} className="h-full">
      <Panel
        id="chat"
        panelRef={chatPanelRef}
        defaultSize="0%"
        minSize="16%"
        collapsible
        collapsedSize="0%"
        onResize={(size) => setChatCollapsed(size.asPercentage === 0)}
      >
        <div data-chat="true">Chat</div>
      </Panel>
      <Panel
        id="workspace"
        panelRef={workspacePanelRef}
        defaultSize="100%"
        minSize="25%"
        collapsible
        collapsedSize="0%"
      >
        {ready ? (
          <PipelineCanvas
            projectId={projectId}
            orderedNodes={nodes}
            triggers={definition.triggers}
            graphNodesByKey={graphNodes as never}
            runNodesByKey={runNodes as never}
            connectorsById={emptyMap}
            nodeTypes={empty}
            transforms={empty}
            onMoveNode={moveTriggerNode}
            onSelect={ignore}
            onSelectTrigger={(trigger) => {
              proof.selectedTrigger = trigger.id;
            }}
          />
        ) : (
          <div>Loading workflow</div>
        )}
      </Panel>
    </Group>
  );
}
export function Proof() {
  const [tab, setTab] = useState(
    new URLSearchParams(location.search).get("case") ?? "benchmark",
  );
  const [value, setValue] = useState(newBenchmark("privacy"));
  const [manager, setManager] = useState(true);
  return (
    <main className="flex h-screen flex-col p-4">
      <nav className="flex gap-4 pb-3">
        {["benchmark", "accounts", "workflow"].map((name) => (
          <button
            key={name}
            onClick={() => {
              setTab(name);
              setManager(true);
            }}
          >
            {name}
          </button>
        ))}
      </nav>
      <div className="min-h-0 flex-1 overflow-auto">
        {tab === "benchmark" && (
          <FieldSuggestions.Provider value={fields}>
            <BenchmarkFields
              context={{ projectId, tenantId: null }}
              options={options}
              value={value}
              onChange={setValue}
              dimensions={[]}
              keys={[]}
              sourceNames={{ scores: "Scores" }}
              rememberSource={() => {}}
            />
          </FieldSuggestions.Provider>
        )}
        {tab === "accounts" && manager && (
          <ConfirmProvider>
            <ConnectionManager
              initialAccountId="account"
              projectId={projectId}
              projects={[{ id: projectId, name: "Project" }]}
              onClose={() => setManager(false)}
              onConnect={() => {}}
            />
          </ConfirmProvider>
        )}
        {tab === "workflow" && <Workflow />}
      </div>
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<Proof />);
