import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { isValidElement, type ReactNode } from "react";

const harness = vi.hoisted(() => ({
  states: [] as unknown[],
  cursor: 0,
  runEffects: false,
  search: "",
  setSearch: vi.fn(),
  apiFetch: vi.fn(),
  connections: {
    data: null as unknown,
    error: null as string | null,
    reload: vi.fn(),
  },
}));
vi.mock("react", async (original) => ({
  ...(await original<typeof import("react")>()),
  useState: (initial: unknown) => {
    const index = harness.cursor++;
    if (!(index in harness.states)) harness.states[index] = initial;
    return [
      harness.states[index],
      (next: unknown) => {
        harness.states[index] =
          typeof next === "function"
            ? (next as (value: unknown) => unknown)(harness.states[index])
            : next;
      },
    ];
  },
  useEffect: (effect: () => void) => {
    if (harness.runEffects) effect();
  },
}));
vi.mock("react-router-dom", () => ({
  useLocation: () => ({
    pathname: "/projects/p1/setup",
    search: "?request=r1",
  }),
  useParams: () => ({ connectorType: "postgres", projectId: "p1" }),
  useNavigate: () => vi.fn(),
  useSearchParams: () => [new URLSearchParams(harness.search), harness.setSearch],
  Link: ({ children }: { children: ReactNode }) => <a>{children}</a>,
}));
vi.mock("@/lib/i18n", async (original) => ({
  ...(await original<typeof import("@/lib/i18n")>()),
  defineSourceText: (text: string, values?: Record<string, string>) =>
    text.replace(/\{(\w+)\}/g, (match, key: string) => values?.[key] ?? match),
}));
vi.mock("@/lib/format", () => ({ formatRelativeAge: () => "2 hours ago" }));
vi.mock("@/api/client", () => ({ apiFetch: harness.apiFetch }));
vi.mock("@/providers/ConfirmProvider", () => ({ useConfirm: () => vi.fn() }));
vi.mock("@/hooks/useActiveProject", () => ({
  useActiveProject: () => ({ projects: [{ id: "p1", name: "Plant" }] }),
}));
vi.mock("@/modules/admin/connectors/AddConnectorDialog", () => ({
  AddConnectorDialog: () => null,
}));
vi.mock("@/modules/admin/connectors/ConnectorLogo", () => ({
  ConnectorLogo: () => null,
}));
vi.mock("@/modules/connections/useProjectConnections", () => ({
  useProjectConnections: () => harness.connections,
}));
vi.mock("@/modules/connections/useSignInReturn", () => ({
  useSignInReturn: () => ({}),
}));
vi.mock("@/modules/connections/loginRequests", async (original) => ({
  ...(await original<typeof import("./loginRequests")>()),
  useLoginRequests: () => ({
    data: { incoming: [], outgoing: [], can_ask: false },
    error: null,
    reload: vi.fn(),
  }),
}));
import { ConnectCard } from "./ConnectCard";
import { ConnectionEntryPage } from "@/pages/ConnectionEntryPage";
import { ProjectConnectionsPage } from "@/pages/ProjectConnectionsPage";
import { AccountDetailView } from "@/modules/connections/directory/AccountDetailView";
import { SourceDetailView } from "@/modules/connections/directory/SourceDetailView";
import { SyncInventoryView } from "@/modules/connections/directory/SyncInventoryView";
import { AddConnectorDialog } from "@/modules/admin/connectors/AddConnectorDialog";

function reset() {
  harness.cursor = 0;
}
function find(
  node: ReactNode,
  match: (element: {
    type: unknown;
    props: Record<string, unknown>;
  }) => boolean,
): { type: unknown; props: Record<string, unknown> } | undefined {
  if (Array.isArray(node))
    return node.map((child) => find(child, match)).find(Boolean);
  if (!isValidElement<Record<string, unknown>>(node)) return;
  if (match(node as never)) return node as never;
  return find(node.props.children as ReactNode, match);
}
function click(node: ReactNode, label: string) {
  const target = find(
    node,
    (item) => item.type !== "div" && item.props.children === label,
  );
  (target!.props.onClick as () => void)();
}

beforeEach(() => {
  harness.states = [];
  harness.cursor = 0;
  harness.runEffects = false;
  harness.search = "";
  harness.setSearch = vi.fn();
  harness.apiFetch.mockReset();
  harness.connections = { data: null, error: null, reload: vi.fn() };
});

describe("ConnectCard", () => {
  const spec = { connector_type: "postgres", display_name: "PostgreSQL" };
  it("opens the dialog locked to the project and connector, then reports success", () => {
    const onConnected = vi.fn();
    harness.states = [spec];
    const props = {
      projectId: "p1",
      connectorType: "postgres",
      requireBackground: true,
      onConnected,
    };
    reset();
    expect(renderToStaticMarkup(ConnectCard(props) as never)).toContain(
      "PostgreSQL",
    );
    reset();
    click(ConnectCard(props), "Connect");
    reset();
    const dialog = find(
      ConnectCard(props),
      (item) => item.type === AddConnectorDialog,
    )!;
    expect(dialog.props).toMatchObject({
      initialProjectId: "p1",
      initialConnectorType: "postgres",
      lockProjectId: true,
      requireBackground: true,
      oauthNext: "/projects/p1/setup?request=r1",
      projects: [{ id: "p1", name: "Plant" }],
    });
    (dialog.props.onCreated as (connector: { id: string }) => void)({
      id: "c1",
    });
    expect(onConnected).toHaveBeenCalledWith("c1");
    reset();
    expect(renderToStaticMarkup(ConnectCard(props) as never)).toContain(
      "Connect another",
    );
  });
  it("shows the load error and a retry instead of a dead button", () => {
    harness.states = [null, "Not found"];
    reset();
    const markup = renderToStaticMarkup(
      ConnectCard({
        projectId: "p1",
        connectorType: "nope",
        onConnected: vi.fn(),
      }) as never,
    );
    expect(markup).toContain("Not found");
    expect(markup).toContain("Try again");
  });
});

describe("ConnectCard sign-in that is not set up", () => {
  const card = () =>
    ConnectCard({ projectId: "p1", connectorType: "google_drive", onConnected: vi.fn() });
  const spec = { connector_type: "google_drive", display_name: "Google Drive" };
  it("says so instead of offering a Connect button that cannot work", () => {
    harness.states = [spec, null, false, false, 0, "unavailable"];
    reset();
    const markup = renderToStaticMarkup(card() as never);
    expect(markup).toContain("Sign-in is not set up on this Lodge");
    expect(markup).not.toContain("<button");
  });
  it("offers an administrator the setup", () => {
    harness.states = [spec, null, false, false, 0, "set_up"];
    reset();
    expect(renderToStaticMarkup(card() as never)).toContain("Set up");
  });
});

const POLICY = {
  allow_personal: true,
  allow_sharing: true,
  allow_writes: true,
  allow_background: true,
};

function pageData(overrides: Record<string, unknown>) {
  return {
    typeNames: { postgres: "PostgreSQL", gmail: "Gmail", slack: "Slack", hubspot: "HubSpot" },
    types: [],
    shareHints: [],
    accounts: [],
    connections: [],
    supportedActions: {},
    policy: POLICY,
    canShareTenant: false,
    ...overrides,
  };
}

function pageView() {
  reset();
  const page = ProjectConnectionsPage() as unknown as {
    type: (props: unknown) => ReactNode;
    props: unknown;
  };
  return page.type(page.props);
}

describe("ProjectConnectionsPage", () => {
  it("renders a single Connections list without redundant tabs and folds teammate share hints below", () => {
    harness.connections.data = pageData({
      shareHints: [{ connector_type: "slack", owner_name: "Jonas Tilley" }],
    });
    reset();
    const markup = renderToStaticMarkup(ProjectConnectionsPage() as never);
    expect(markup).toContain("Nothing is connected to this project yet");
    expect(markup).toContain("1 tool connected by a teammate isn&#x27;t shared here");
    expect(markup).toContain("Ask Jonas Tilley to share it with this project, or connect your own.");
    expect(markup).toContain("Connect your own");
    expect(markup).not.toContain('role="tablist"');
  });
  it("shows an empty state, a skeleton while loading, and errors with retry", () => {
    harness.connections.data = pageData({});
    reset();
    expect(renderToStaticMarkup(ProjectConnectionsPage() as never)).toContain(
      "Nothing is connected to this project yet",
    );
    harness.connections.data = null;
    reset();
    expect(renderToStaticMarkup(ProjectConnectionsPage() as never)).toContain(
      "Loading connections",
    );
    harness.connections.error = "Boom";
    reset();
    const markup = renderToStaticMarkup(ProjectConnectionsPage() as never);
    expect(markup).toContain("Boom");
    expect(markup).toContain("Try again");
  });
});

describe("ConnectionEntryPage", () => {
  it("accepts a connector type that does not use OAuth", async () => {
    harness.runEffects = true;
    harness.apiFetch.mockImplementation(async (path: string) =>
      path === "/projects"
        ? [{ id: "p1", name: "Plant" }]
        : [
            {
              connector_type: "postgres",
              display_name: "PostgreSQL",
              supports_oauth: false,
            },
          ],
    );
    reset();
    ConnectionEntryPage({ action: "connect" });
    await vi.waitFor(() => expect(harness.states[5]).toBeTruthy());
    expect(harness.states[1]).toBeNull();
    reset();
    const dialog = find(
      ConnectionEntryPage({ action: "connect" }),
      (item) => item.type === AddConnectorDialog,
    )!;
    expect(dialog.props).toMatchObject({
      initialConnectorType: "postgres",
      lockProjectId: true,
    });
  });
  it("reports an unknown connector type", async () => {
    harness.runEffects = true;
    harness.apiFetch.mockImplementation(async (path: string) =>
      path === "/projects" ? [{ id: "p1", name: "Plant" }] : [],
    );
    reset();
    ConnectionEntryPage({ action: "connect" });
    await vi.waitFor(() =>
      expect(harness.states[1]).toBe("This connection is unavailable."),
    );
  });
});

const INBOX = {
  id: "s1",
  account_id: null,
  connector_type: "gmail",
  display_name: "Inbox",
  status: "active",
  consecutive_failures: 0,
  last_error_kind: null,
  last_sync_at: null,
};

it("opens the clicked login's page from the sync list", () => {
  harness.connections.data = pageData({
    accounts: [
      {
        id: "personal-account",
        display_name: "Research account",
        connector_type: "gmail",
        status: "active",
        is_owner: true,
        owner_name: "Me",
        audience: "personal",
        project_ids: [],
        allowed_actions: ["read"],
        background_enabled: false,
        resource_config: {},
      },
    ],
  });
  const syncs = find(pageView(), (element) => element.type === SyncInventoryView)!;
  (syncs.props.onOpenAccount as (accountId: string) => void)("personal-account");
  const detail = find(pageView(), (element) => element.type === AccountDetailView)!;
  expect(detail.props).toMatchObject({
    projectId: "p1",
    projects: [{ id: "p1", name: "Plant" }],
  });
  expect((detail.props.account as { id: string }).id).toBe("personal-account");
});

it("opens the connection a link names, then clears the link from the address", () => {
  harness.connections.data = pageData({ connections: [INBOX] });
  harness.search = "connection=s1";
  harness.runEffects = true;
  pageView();
  harness.runEffects = false;
  const detail = find(pageView(), (element) => element.type === SourceDetailView)!;
  expect((detail.props.source as { id: string }).id).toBe("s1");
  expect(harness.setSearch).toHaveBeenCalledWith(expect.any(Function), { replace: true });
  const update = harness.setSearch.mock.calls[0][0] as (
    current: URLSearchParams,
  ) => URLSearchParams;
  expect(update(new URLSearchParams("connection=s1&tab=x")).toString()).toBe("tab=x");
});


it("opens the guided wizard for a linked provider and clears the type param", () => {
  harness.connections.data = pageData({ types: [{ connector_type: "gmail", display_name: "Gmail" }] });
  harness.search = "type=gmail";
  harness.runEffects = true;
  pageView();
  harness.runEffects = false;
  const dialog = find(pageView(), (element) => element.type === AddConnectorDialog)!;
  expect(dialog.props).toMatchObject({
    initialConnectorType: "gmail",
    initialProjectId: "p1",
    lockProjectId: true,
    mode: "project",
  });
  const update = harness.setSearch.mock.calls[0][0] as (current: URLSearchParams) => URLSearchParams;
  expect(update(new URLSearchParams("type=gmail&tab=x")).toString()).toBe("tab=x");
});

it("opens the guided wizard from the Connect button and opens the new connection page on finish", () => {
  harness.connections.data = pageData({ connections: [INBOX] });
  const view = pageView();
  const connectBtn = find(
    view,
    (element) =>
      element.type !== "div" &&
      Array.isArray(element.props.children) &&
      element.props.children.includes("Connect"),
  )!;
  (connectBtn.props.onClick as () => void)();
  const dialog = find(pageView(), (element) => element.type === AddConnectorDialog)!;
  expect(dialog.props).toMatchObject({
    initialConnectorType: null,
    initialProjectId: "p1",
    lockProjectId: true,
    mode: "project",
  });
  (dialog.props.onCreated as (connector: { id: string }) => void)({ id: "s1" });
  expect(harness.connections.reload).toHaveBeenCalled();
  const detail = find(pageView(), (element) => element.type === SourceDetailView)!;
  expect((detail.props.source as { id: string }).id).toBe("s1");
});
