import { Link, useNavigate, useParams, useLocation } from "react-router-dom";
import { useState } from "react";
import { useWorkspacePageNavigation } from "./WorkspacePageNavigation";
import { useAssetTabTitle } from "./AssetTabContext";
export function EntityPage() {
  const { assetId } = useParams();
  const navigate = useNavigate();
  useAssetTabTitle(`Info ${assetId}`);
  return (
    <>
      <Link to="/projects/p/files/second">Related file</Link>
      <button
        onClick={() =>
          navigate(`/projects/p/entities/${assetId}-copy`, { replace: true })
        }
      >
        Follow branch copy
      </button>
    </>
  );
}
export function InfoPage() {
  const { assetId } = useParams();
  useAssetTabTitle(`Info ${assetId}`);
  return (
    <>
      <span>Asset {assetId}</span>
      <Link to="/projects/p/files/second">Related file</Link>
    </>
  );
}
export function RedirectPage() {
  const navigate = useNavigate();
  return (
    <>
      <button
        onClick={() =>
          navigate(
            "/projects/p/research?workspace_kind=transform&workspace_id=sheet",
          )
        }
      >
        Resolve spreadsheet
      </button>
      <button
        onClick={() => navigate("/projects/p/tables/table", { replace: true })}
      >
        Show table page
      </button>
    </>
  );
}
export function LibraryPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [filter, setFilter] = useState("");
  return (
    <>
      <input
        aria-label="Library filter"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
      />
      <span aria-label="Library location">{location.search}</span>
      <button onClick={() => navigate("?folder=one")}>Folder one</button>
      <button onClick={() => navigate("?folder=two")}>Folder two</button>
      <Link to="/projects/p/files/first">Asset info</Link>
      <button
        onClick={() =>
          navigate(
            "/projects/p/research?workspace_kind=transform&workspace_id=sql",
          )
        }
      >
        Open SQL
      </button>
      <button onClick={() => navigate("/projects/p/home")}>Home</button>
      <button
        onClick={() =>
          navigate("/projects/p/home", { state: { from: "library" } })
        }
      >
        Home with state
      </button>
      <button onClick={() => navigate("/projects/p/tables/table/open")}>
        Open table
      </button>
    </>
  );
}

export function ProjectPage() {
  const { pathname } = useLocation();
  const name = pathname.split("/").at(-1)!;
  const [draft, setDraft] = useState("");
  useAssetTabTitle(name);
  return (
    <input
      aria-label={`${name} draft`}
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
    />
  );
}

export {
  LibraryPage as ProjectWorkspacePage,
  ProjectPage as ProjectSetupPage,
  ProjectPage as ProjectAppStorePage,
  ProjectPage as ProjectStartFromAppPage,
  ProjectPage as ProjectDataPage,
  ProjectPage as ProjectConnectionsPage,
  ProjectPage as BranchesPage,
  ProjectPage as ProjectMembersPage,
  ProjectPage as ProjectAppsAccessPage,
  RedirectPage as DataTableOpenRedirectPage,
  InfoPage as DocumentInfoPage,
  InfoPage as DocumentOpenRedirectPage,
  InfoPage as FileInfoPage,
  InfoPage as VideoInfoPage,
  InfoPage as VideoOpenRedirectPage,
  InfoPage as DataTableInfoPage,
  InfoPage as DataTablePickRedirectPage,
  EntityPage as EntityInfoPage,
  InfoPage as NetworkHubPage,
  InfoPage as DocumentWorkspaceHubPage,
  InfoPage as VideoWorkspaceHubPage,
  InfoPage as PublicationHubPage,
  InfoPage as SpreadsheetHubPage,
  InfoPage as OntologyStudioHubPage,
  InfoPage as AppWorkspaceHubPage,
  InfoPage as AppDataPage,
  InfoPage as WorkflowAutomationHubPage,
  InfoPage as TransformHubPage,
  InfoPage as ModelDetailPage,
  InfoPage as NetworkView,
};

export function EditorPage() {
  const [draft, setDraft] = useState("");
  const openPage = useWorkspacePageNavigation();
  return (
    <>
      <button onClick={() => openPage("/projects/p/entities/record")}>
        Open record
      </button>
      <input
        aria-label="Editor draft"
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
      />
    </>
  );
}
