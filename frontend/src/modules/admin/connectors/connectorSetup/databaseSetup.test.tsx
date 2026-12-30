// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ConnectorTypeSpec, SchemaFormValue } from "@/api/types";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/api/client", () => ({
  apiFetch: mocks.apiFetch,
  ApiRequestError: class extends Error {
    detail?: string;
    constructor(detail: string) {
      super(detail);
      this.detail = detail;
    }
  },
}));

import { ApiRequestError } from "@/api/client";
import { ChooseTablesStep } from "./DatabaseSteps";
import { parseDatabaseAddress, settleSelection, type DatabaseTable } from "./databaseTables";
import { connectorSetupStages } from "./helpers";
import type { AddConnectorCreatePayload } from "./types";
import { useConnectorSetup } from "./useConnectorSetup";

const text = { type: "string" };
const postgres = {
  connector_type: "postgres_readonly",
  display_name: "Postgres",
  config_schema: {
    type: "object",
    required: ["host", "database", "username", "tables"],
    properties: {
      host: text,
      port: { type: "integer", default: 5432 },
      database: text,
      username: text,
      schema: { type: "string", default: "public" },
      tables: { type: "array", items: { type: "string" } },
      materialize_tables: { type: "boolean" },
    },
  },
  credentials_schema: {
    type: "object",
    required: ["password"],
    properties: { password: text },
  },
  supports_oauth: false,
  features: {},
  write_record_types: [],
} as unknown as ConnectorTypeSpec;

const table = (name: string, extra: Partial<DatabaseTable> = {}): DatabaseTable => ({
  schema_name: "public",
  name,
  rows: 1200,
  columns: ["id", "city"],
  can_sync: true,
  ...extra,
});

let host: HTMLDivElement;
let root: Root;
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  mocks.apiFetch.mockReset();
});

describe("a pasted database address", () => {
  it("fills in every field, decoding the password", () => {
    expect(parseDatabaseAddress("postgresql://ann:p%40ss@db.example.com:6543/shop?sslmode=require")).toEqual({
      config: { host: "db.example.com", port: 6543, database: "shop", username: "ann" },
      password: "p@ss",
    });
    expect(parseDatabaseAddress("postgres://db.example.com:80/shop")?.config.port).toBe(80);
  });
  it("leaves a plain host alone", () => {
    expect(parseDatabaseAddress("db.example.com")).toBeNull();
  });
});

describe("choosing tables", () => {
  let config: SchemaFormValue;
  const show = (tables: DatabaseTable[]) =>
    act(() =>
      root.render(
        <ChooseTablesStep
          list={{ tables, more: false }}
          config={config}
          onChange={(next) => {
            config = next;
            show(tables);
          }}
        />,
      ),
    );
  const boxes = () => [...host.querySelectorAll<HTMLInputElement>("input[type=checkbox]")];

  it("ticks tables by name and never one a sync cannot follow", () => {
    config = { schema: "public", tables: [] };
    show([table("orders"), table("stores"), table("notes", { can_sync: false })]);
    act(() => boxes()[1].click());
    expect(config.tables).toEqual(["stores"]);
    expect(boxes()[2].disabled).toBe(true);
    act(() => [...host.querySelectorAll("button")].find((b) => b.textContent === "Select all")!.click());
    expect(config.tables).toEqual(["stores", "orders"]);
  });

  it("asks for a schema only when there is more than one, and clears the ticks on a change", () => {
    config = { schema: "public", tables: ["orders"] };
    show([table("orders")]);
    expect(host.querySelector("select")).toBeNull();
    show([table("orders"), table("leads", { schema_name: "sales" })]);
    const select = host.querySelector("select")!;
    act(() => {
      select.value = "sales";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(config).toEqual({ schema: "sales", tables: [] });
  });

  it("drops ticked tables the database does not have", () => {
    expect(
      settleSelection({ schema: "old", tables: ["orders", "gone"] }, { tables: [table("orders")], more: false }),
    ).toEqual({ schema: "public", tables: ["orders"], materialize_tables: true });
  });
});

describe("database setup", () => {
  let setup: ReturnType<typeof useConnectorSetup>;
  const created: AddConnectorCreatePayload[] = [];
  const props = {
    projects: [{ id: "p1", name: "Shop" }],
    initialProjectId: "p1",
    initialConnectorType: "postgres_readonly",
    createConnector: async (payload: AddConnectorCreatePayload) => {
      created.push(payload);
      return { id: "c1" } as never;
    },
    onClose: () => {},
    onCreated: () => {},
  };
  const Harness = () => {
    setup = useConnectorSetup(props as never);
    return null;
  };
  let listing: () => unknown;
  let saved: unknown[];
  const listed = () =>
    mocks.apiFetch.mock.calls
      .filter(([path]) => path === "/connectors/database-tables")
      .map(([, init]) => JSON.parse(init.body));
  const start = async () => {
    mocks.apiFetch.mockImplementation(async (path: string) => {
      if (path === "/connectors/types") return [postgres];
      if (path === "/connectors/database-tables") return listing();
      if (path.startsWith("/connectors?")) return saved;
      return { accounts: [], share_hints: [], supported_actions: {}, can_share_tenant: false };
    });
    await act(async () => root.render(<Harness />));
  };
  const signIn = () =>
    act(async () => {
      setup.setConfig({ host: "db.example.com", database: "shop", username: "ann" });
      setup.setCredentials({ password: "pw" });
    });
  beforeEach(() => {
    created.length = 0;
    saved = [];
    listing = () => ({ tables: [table("orders")], more: false });
  });

  it("signs in before it offers tables, and skips both for a login already connected", () => {
    expect(connectorSetupStages(postgres, "", {}).stages).toEqual(["database", "tables", "access", "review"]);
    expect(connectorSetupStages(postgres, "account", {}).stages).toEqual(["source", "review"]);
  });

  it("lists the tables, needs one ticked, and connects it", async () => {
    await start();
    await act(async () => setup.advance());
    expect(listed()).toEqual([]);
    await signIn();
    await act(async () => setup.advance());
    expect(listed()).toEqual([
      { project_id: "p1", host: "db.example.com", port: 5432, database: "shop", username: "ann", password: "pw" },
    ]);
    expect(setup.stage).toBe("tables");
    await act(async () => setup.advance());
    expect(setup.stage).toBe("tables");
    expect(setup.submitError).toBe("Choose at least one table.");
    await act(async () => setup.setConfig({ ...setup.effectiveConfig, tables: ["orders"] }));
    await act(async () => setup.advance());
    expect(setup.stage).toBe("access");
    await act(async () => setup.handleSubmit());
    expect(created[0].config).toMatchObject({ schema: "public", tables: ["orders"], materialize_tables: true });
  });

  it("stays on the sign-in and says what was wrong with it", async () => {
    listing = () => {
      throw new (ApiRequestError as unknown as new (detail: string) => Error)("The username or password is not right.");
    };
    await start();
    await signIn();
    await act(async () => setup.advance());
    expect(setup.stage).toBe("database");
    expect(setup.submitError).toBe("The username or password is not right.");
  });

  it("uses a saved sign-in with the address it was saved for", async () => {
    saved = [
      {
        id: "s1",
        connector_type: "postgres_readonly",
        display_name: "Shop database",
        status: "active",
        account_id: null,
        config_json: { host: "saved.example.com", port: 6000, database: "shop", username: "ann", tables: ["x"] },
      },
    ];
    await start();
    await act(async () => setup.savedKey.setReuseId("s1"));
    await act(async () => setup.advance());
    expect(listed()).toEqual([
      {
        project_id: "p1",
        host: "saved.example.com",
        port: 6000,
        database: "shop",
        username: "ann",
        reuse_credentials_from_connector_id: "s1",
      },
    ]);
    expect(setup.effectiveConfig).toMatchObject({ host: "saved.example.com", tables: [] });
  });
});
