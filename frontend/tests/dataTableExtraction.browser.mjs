/** Verify the full extraction workflow against an explicit origin using fixture APIs only. */
import { chromium, webkit } from "playwright";
import { homedir } from "node:os";
import { execFileSync } from "node:child_process";
execFileSync(`${homedir()}/.codex/bin/codex-browser-guard`, ["check"], {
  stdio: "inherit",
});
const project = "11111111-1111-4111-8111-111111111111",
  workspace = "22222222-2222-4222-8222-222222222222";
const origin = process.argv[2];
if (!origin) throw Error("Pass frontend origin");
const stamp = "2026-10-20T00:00:00Z";
const asset = {
  asset_id: "33333333-3333-4333-8333-333333333333",
  asset_kind: "datatable",
  name: "DataTable extraction verification",
  row_count: 1,
  updated_at: stamp,
  live_transaction_id: null,
  status: "up_to_date",
  reason: "",
  contract_mode: "entities_only",
  contract_status: "configured",
  contract_reason: "",
  missing_contract_items: [],
  required_components: [],
  disabled_components: [],
  entity_types: ["very_long_ontology_type_name_for_layout_verification"],
  resolution_modes: {
    very_long_ontology_type_name_for_layout_verification: "deterministic_only",
  },
  relationship_projectors: [],
  contract_policy: {
    policy_id: "policy",
    inherited: false,
    entity_type_scope: "selected",
    relationship_type_scope: "selected",
    allowed_entity_types: [],
    allowed_relationship_types: [],
    tabular_entity_projection_mode: "mapping",
  },
  mapping_count: 1,
  profile_status: "current",
  latest_profile_at: null,
  latest_materialized_at: stamp,
  latest_materialization_status: "succeeded",
  entity_count: 1,
  relationship_count: 0,
  failed_row_count: 0,
};
const types = Array.from({ length: 40 }, (_, i) => ({
  id: `type-${i}`,
  name: `type_${i}`,
  display_name: `Type ${i}`,
  properties: [],
}));
const queue = {
  eligible_documents: 0,
  executions: 0,
  documents_without_execution: 0,
  documents_with_multiple_executions: 0,
  invalid_dedupe_key_executions: 0,
  queued: 0,
  running: 1,
  succeeded: 0,
  dead_letter: 0,
  cancelled: 0,
  non_succeeded_executions: 0,
  stale_succeeded_executions: 0,
  oldest_queued_at: null,
  oldest_running_started_at: null,
  oldest_dead_lettered_at: null,
  oldest_cancelled_at: null,
};
const mapping = {
  id: "44444444-4444-4444-8444-444444444444",
  project_id: project,
  datatable_id: asset.asset_id,
  status: "active",
  name: "Orders mapping",
  version: 1,
  mapping_config: {
    entity_type: "type_0",
    identity_columns: ["id"],
    property_mappings: [],
  },
  projector_status: null,
};
const run = {
  id: "55555555-5555-4555-8555-555555555555",
  project_id: project,
  datatable_id: asset.asset_id,
  mapping_id: mapping.id,
  status: "queued",
  stage: "queued",
  rows_processed: 0,
  rows_total: 12,
  row_count: 12,
  entity_count: 0,
  failed_row_count: 0,
  relationship_count: 0,
  health: {},
  execution_options: {},
  cancel_requested_at: null,
};
let releaseMappings,
  holdMappings = true,
  releaseTable,
  holdTable = false,
  failMappings = false,
  projectReads = 0,
  starts = 0,
  cancels = 0;
const engine = process.argv[3] ?? "chromium";
const browser = await (engine === "webkit" ? webkit : chromium).launch(
  engine === "webkit"
    ? { headless: true }
    : { channel: "chrome", headless: true },
);
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
page.setDefaultTimeout(12000);
const errors = [],
  paths = new Set();
page.on("pageerror", (e) => errors.push(e.message));
try {
  await page.route("**/api/**", async (route) => {
    const req = route.request(),
      url = new URL(req.url());
    if (!url.pathname.startsWith("/api/")) {
      await route.continue();
      return;
    }
    const path = url.pathname.slice(4);
    paths.add(path);
    let json = [];
    const conversation = "55555555-5555-4555-8555-555555555555";
    if (path.endsWith("/tabs") || path.endsWith("/seed")) {
      await route.fulfill({ json: {
        tabs: [{ id: "fixture-tab", conversation_id: conversation, position: 0,
          workspace_kind: "ontology", workspace_id: workspace,
          workspace_name: "Data Map", is_active: true, opened_at: stamp }],
        active_tab_id: "fixture-tab",
      } });
      return;
    }
    if (path === "/research/conversations" && req.method() === "POST") {
      await route.fulfill({ json: { id: conversation, project_id: project, title: "Fixture conversation" } });
      return;
    }
    if (path.endsWith("/ontology/tabular/mappings")) {
      if (!url.searchParams.has("datatable_id")) projectReads++;
      if (holdMappings) {
        await new Promise((resolve) => {
          releaseMappings = resolve;
        });
        holdMappings = false;
      }
      if (failMappings) {
        await route.fulfill({
          status: 500,
          json: { detail: "Mapping lookup unavailable" },
        });
        return;
      }
      json = [mapping];
    } else if (path.startsWith("/tables/")) {
      if (holdTable)
        await new Promise((resolve) => {
          releaseTable = resolve;
        });
      if (url.searchParams.get("include_maintenance") !== "false")
        throw Error("Table lookup includes maintenance");
      json = {
        id: asset.asset_id,
        project_id: project,
        display_name: asset.name,
        pg_table_name: "orders",
        columns: [{ name: "id", type: "text" }],
        row_count: 12,
      };
    } else if (path.endsWith("/materialize")) {
      starts++;
      json = run;
    } else if (path.endsWith("/cancel")) {
      cancels++;
      run.status = "cancelled";
      run.cancel_requested_at = stamp;
      json = run;
    } else if (path.includes("/materialization-runs/")) json = run;
    else if (path === "/auth/me")
      json = {
        id: "release-verifier",
        user_id: "release-verifier",
        email: "release@example.invalid",
        name: "Release verifier",
        is_admin: true,
        force_password_change: false,
      };
    else if (path === "/users/me/locale") json = { locale_preference: "en" };
    else if (path === "/i18n/locales")
      json = [
        {
          code: "en",
          native_name: "English",
          english_name: "English",
          rtl: false,
        },
      ];
    else if (path === "/branding") json = {};
    else if (path === "/projects")
      json = [{ id: project, name: "Release verification", role: "admin" }];
    else if (path === `/projects/${project}`)
      json = { id: project, name: "Release verification", role: "admin" };
    else if (path.endsWith("/entitlements"))
      json = {
        project_id: project,
        capabilities: [
          "ontology.build.read",
          "ontology.build.write",
          "ontology.schema.read",
          "ontology.schema.write",
          "ontology.workspace.read",
        ],
        role_keys: ["admin"],
        source: "fixture",
      };
    else if (path.includes("/manifest/")) json = { assets: [], workspaces: [] };
    else if (path === `/ontology-workspaces/${workspace}`)
      json = {
        id: workspace,
        project_id: project,
        name: "Release verification",
        description: null,
        settings_json: {},
        created_at: stamp,
        updated_at: stamp,
        archived_at: null,
      };
    else if (path.endsWith("/validation"))
      json = { generated_at: stamp, counts: {}, issues: [], ok: true };
    else if (path === "/admin/ontology/status") {
      json = {
        project_id: project,
        batch: null,
        queue,
        runs: {
          running: 0,
          latest_started_at: null,
          latest_completed_at: stamp,
        },
        graph: { entities: 1, relationships: 0 },
        tabular_materializations: {
          queued: 0,
          running: 0,
          stalled: 0,
          latest_updated_at: null,
        },
        funnel: null,
      };
    } else if (path === "/admin/ontology/completeness")
      json = {
        project_id: project,
        policy: {},
        summary: { total_assets: 1 },
        assets: [asset],
        document_entity_queue: queue,
      };
    else if (path === "/admin/entity-types") json = types;
    else if (path === "/admin/relationship-types")
      json = [
        {
          id: "related",
          name: "related_to",
          display_name: "Related to",
          inference_enabled: true,
          from_entity_type: "*",
        },
      ];
    else if (
      path.startsWith("/admin/ontology/projection-policies") &&
      req.method() !== "GET"
    ) {
      json = { id: "policy", ...req.postDataJSON() };
    } else if (path === "/admin/ontology/projection-policies") {
      json = {
        policies: [
          {
            id: "policy",
            enabled: true,
            metadata_json: { ontology_contract_mode: "entities_only" },
          },
        ],
      };
    } else if (path.includes("/projection-runs"))
      json = { items: [], total: 0 };
    else if (path.endsWith("/active-work")) json = { items: [] };
    else if (path.endsWith("/branches"))
      json = { branches: [], active_branch_id: null };
    else if (path.includes("/curation/counts")) json = {};
    else if (path.endsWith("/capabilities")) json = {};
    await route.fulfill({ json });
  });
  await page.goto(
    `${origin}/projects/${project}/workspaces/ontology/${workspace}/standalone?section=extraction&tab=sources`,
  );
  await page
    .getByRole("button", { name: "New extraction run", exact: true })
    .click();
  await page.getByRole("radio", { name: /Table rows/ }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page
    .getByRole("combobox", { name: "Table", exact: true })
    .selectOption(asset.asset_id);
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page
    .getByRole("status")
    .filter({ hasText: "Loading mappings" })
    .waitFor();
  if (
    await page
      .getByRole("button", { name: "Configure mapping", exact: true })
      .isEnabled()
  )
    throw Error("Configuration enabled before mapping lookup");
  releaseMappings();
  await page
    .getByRole("button", { name: "Start extraction", exact: true })
    .waitFor();
  if (
    (await page
      .getByRole("combobox", { name: "Mapping", exact: true })
      .inputValue()) !== mapping.id
  )
    throw Error("Single active mapping not selected");
  await page
    .getByRole("button", { name: "Start extraction", exact: true })
    .click();
  await page.getByTestId("materialization-progress").waitFor();
  await page
    .getByRole("button", { name: "Cancel materialization", exact: true })
    .click();
  await page.getByText("Cancelled", { exact: true }).waitFor();
  if (starts !== 1 || cancels !== 1)
    throw Error("Run enqueue or cancellation missing");
  await page
    .getByRole("dialog", { name: "New extraction run" })
    .getByRole("button", { name: "Close", exact: true })
    .first()
    .click();
  holdTable = true;
  await page
    .getByRole("button", { name: "New extraction run", exact: true })
    .click();
  await page.getByRole("radio", { name: /Table rows/ }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page
    .getByRole("button", { name: "Configure mapping", exact: true })
    .click();
  await page.getByText(/1 active mapping can materialize/).waitFor();
  await page.getByText("Loading table columns…", { exact: true }).waitFor();
  if ((await page.locator("body").innerText()).includes("No active mapping"))
    throw Error("False empty mapping status");
  if (projectReads !== 0)
    throw Error("Opening mapping scanned project mappings");
  if (
    !(await page
      .getByRole("button", { name: "Materialize now", exact: true })
      .isEnabled())
  )
    throw Error("Existing mapping blocked by slow columns");
  if ((await page.getByRole("dialog").count()) !== 1)
    throw Error("Existing mapping forced a new configuration wizard");
  releaseTable();
  holdTable = false;
  await page
    .getByText("Loading table columns…", { exact: true })
    .waitFor({ state: "hidden" });
  await page
    .getByRole("dialog", { name: "Table extraction", exact: true })
    .getByRole("button", { name: "Close", exact: true })
    .click();
  await page
    .getByRole("button", { name: "New extraction run", exact: true })
    .click();
  await page.getByRole("radio", { name: /Table rows/ }).check();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page
    .getByRole("button", { name: "Start extraction", exact: true })
    .waitFor();
  failMappings = true;
  await page
    .getByRole("button", { name: "Configure mapping", exact: true })
    .click();
  await page
    .getByRole("alert")
    .filter({ hasText: "Mapping lookup unavailable" })
    .waitFor();
  if ((await page.locator("body").innerText()).includes("No active mapping"))
    throw Error("Failed lookup reported empty status");
  failMappings = false;
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await page.getByText(/1 active mapping can materialize/).waitFor();
  await page.screenshot({ path: "/tmp/lodge-datatable-browser.png" });
  if (errors.length) throw Error(errors.join("; "));
  console.log(
    JSON.stringify({
      result: "PASS",
      origin,
      engine,
      api: "browser-intercepted fixtures; no production writes",
      starts,
      cancels,
      projectReads,
      errors,
      paths: [...paths],
    }),
  );
} catch (e) {
  console.error(
    JSON.stringify({
      result: "FAIL",
      message: e.message,
      url: page.url(),
      body: await page.locator("body").innerText(),
      errors,
      paths: [...paths],
    }),
  );
  process.exitCode = 1;
} finally {
  await browser.close();
}
