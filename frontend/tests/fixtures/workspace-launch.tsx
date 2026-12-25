import { createRoot } from "react-dom/client";
import { useEffect, useRef, useState } from "react";
import { BrowserRouter } from "react-router-dom";
import {
  Group,
  Panel,
  type PanelImperativeHandle,
} from "react-resizable-panels";
import { useResearchWorkspaceRoute } from "../../src/modules/research-agent/useResearchWorkspaceRoute";
import {
  useAgentPanelControl,
  useEmptyChatFallback,
  useWorkspaceLaunchLayout,
  useWorkspacePanelAutoSize,
} from "../../src/modules/research-agent/useResearchViewDomEffects";
import "../../src/index.css";

function Launch() {
  const route = useResearchWorkspaceRoute();
  const {
    chatCollapsed,
    setChatCollapsed,
    workspaceStartsOpen,
    directWorkspaceLaunchRef,
  } = useWorkspaceLaunchLayout({
    urlWorkspaceKind: route.urlWorkspaceKind,
    urlWorkspaceId: route.urlWorkspaceId,
    collapseAgentOnLaunch: route.searchParams.get("agent") === "closed",
    libraryRequested: false,
  });
  const [ready, setReady] = useState(false);
  const chatPanelRef = useRef<PanelImperativeHandle>(null);
  const workspacePanelRef = useRef<PanelImperativeHandle>(null);
  const groupRef = useRef<HTMLDivElement>(null);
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
    tabsOpen: ready || workspaceStartsOpen,
    pickerOpen: false,
  });
  useEmptyChatFallback({
    tabsOpen: ready,
    pickerOpen: false,
    chatCollapsed,
    workspacePending: workspaceStartsOpen && !ready,
    loadingConversation: !ready,
    openAgentPanel,
  });
  useEffect(() => {
    const timer = setTimeout(() => setReady(true), 500);
    return () => clearTimeout(timer);
  }, []);
  return (
    <main className="flex h-screen flex-col">
      <button
        onClick={() =>
          route.setSearchParams({ conversation: "created" }, { replace: true })
        }
      >
        Create conversation
      </button>
      <Group
        orientation="horizontal"
        elementRef={groupRef}
        className="min-h-0 flex-1"
      >
        <Panel
          id="chat"
          panelRef={chatPanelRef}
          defaultSize={chatCollapsed ? "0%" : "30%"}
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
          defaultSize={workspaceStartsOpen ? "100%" : "0%"}
          minSize="25%"
          collapsible
          collapsedSize="0%"
        >
          <div>{ready ? "Workspace ready" : "Loading workspace"}</div>
        </Panel>
      </Group>
    </main>
  );
}
createRoot(document.getElementById("root")!).render(
  <BrowserRouter>
    <Launch />
  </BrowserRouter>,
);
