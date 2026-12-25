import { useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import type { TabState } from "@/hooks/useWorkspaceTabs";
import { WorkspaceTabSet } from "./WorkspaceTabSet";

const noop = () => {};
const sql: TabState = {
  tabId: "sql-tab",
  position: 0,
  workspaceKind: "transform",
  workspaceType: "transform",
  workspaceId: "sql",
  workspaceName: "SQL",
  workspaceData: null,
  history: [],
  historyIndex: 0,
};
export function Harness({
  workspace,
  conversationId = "chat",
  openingWorkspace = false,
}: {
  workspace: boolean;
  conversationId?: string | null;
  openingWorkspace?: boolean;
}) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [tabs, setTabs] = useState<TabState[]>(workspace ? [sql] : []);
  const [active, setActive] = useState<string | null>(
    workspace ? sql.tabId : null,
  );
  const location = useLocation();
  const navigate = useNavigate();
  const renders = useRef(0);
  if (++renders.current > 100)
    throw new Error("Workspace navigation did not settle");
  return (
    <>
      <output>{location.pathname}</output>
      <output aria-label="Current query">{location.search}</output>
      <button
        onClick={() =>
          navigate(
            "/projects/p/research?conversation=chat&page=%2Fprojects%2Fp%2Fresearch%3Fworkspace_kind%3Dtransform%26workspace_id%3Dsql",
          )
        }
      >
        Workspace shortcut
      </button>
      <button
        onClick={() =>
          navigate(
            "/projects/p/research?conversation=chat&page=%2Fprojects%2Fp%2Fconnections",
          )
        }
      >
        Connections shortcut
      </button>
      <WorkspaceTabSet
        projectId="p"
        conversationId={conversationId}
        tabs={tabs}
        activeTabId={active}
        libraryRequested={!workspace && !openingWorkspace}
        openingWorkspace={openingWorkspace}
        onPageState={noop}
        activeWork={[]}
        pickerOpen={pickerOpen}
        onSelectTab={setActive}
        onCloseTab={(id) => setTabs((t) => t.filter((tab) => tab.tabId !== id))}
        onReorderTabs={noop}
        onRequestNewTab={() => setPickerOpen(true)}
        onLauncherOpen={noop}
        onClosePicker={() => setPickerOpen(false)}
        pushSnapshot={noop}
        refsByTabId={new Map()}
        openWorkspace={async (_, id) => {
          const opened =
            id === "sql"
              ? sql
              : {
                  ...sql,
                  tabId: id + "-tab",
                  workspaceId: id,
                  workspaceName: id,
                };
          setTabs((previous) =>
            previous.some((tab) => tab.tabId === opened.tabId)
              ? previous
              : [...previous, opened],
          );
          setActive(opened.tabId);
        }}
      />
    </>
  );
}
