/** Exercise the real Studio route with API fixtures, including background polling. */
export default async function verifyStudioPolling(page, { checkReadiness = false } = {}) {
  const origin = process.env.STUDIO_POLLING_URL;
  if (!origin)
    throw Error("STUDIO_POLLING_URL must name the task-owned frontend");
  const project = "11111111-1111-4111-8111-111111111111",
    workspace = "22222222-2222-4222-8222-222222222222";
  const stamp = "2026-10-20T00:00:00Z";
  const asset = {
    asset_id: "33333333-3333-4333-8333-333333333333",
    asset_kind: "document",
    name: "Release verification source",
    row_count: 1,
    updated_at: stamp,
    live_transaction_id: null,
    status: "up_to_date",
    reason: "",
    contract_mode: "entities_only",
    contract_status: checkReadiness ? "contract_incomplete" : "ready",
    contract_reason: "",
    missing_contract_items: checkReadiness ? ["type_1", "type_2", "type_3"].map(name => `entity_resolution:${name}`) : [],
    required_components: [],
    disabled_components: [],
    entity_types: ["very_long_ontology_type_name_for_layout_verification"],
    resolution_modes: {
      very_long_ontology_type_name_for_layout_verification:
        "deterministic_only",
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
    mapping_count: 0,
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
  let reads = 0,
    statusReads = 0,
    savedPayload = null;
  const errors = [],
    paths = new Set();
  const onError = (e) => errors.push(e.message);
  page.on("pageerror", onError);
  try {
    await page.route("**/api/**", async (route) => {
      if (!new URL(route.request().url()).pathname.startsWith("/api/"))
        return route.continue();
      const req = route.request(),
        url = new URL(req.url()),
        path = url.pathname.slice(4);
      paths.add(path);
      let json = [];
      const conversation = "55555555-5555-4555-8555-555555555555";
      const tabs = {
        tabs: [
          {
            id: "fixture-tab",
            conversation_id: conversation,
            position: 0,
            workspace_kind: "ontology",
            workspace_id: workspace,
            workspace_name: "Fixture Studio",
            is_active: true,
            opened_at: stamp,
          },
        ],
        active_tab_id: "fixture-tab",
      };
      if (path.endsWith("/tabs") || path.endsWith("/seed")) {
        await route.fulfill({ json: tabs });
        return;
      }
      if (path === "/research/conversations" && req.method() === "POST") {
        await route.fulfill({
          json: {
            id: conversation,
            project_id: project,
            title: "Fixture conversation",
          },
        });
        return;
      }

      if (path === "/auth/me")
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
      else if (path.includes("/manifest/"))
        json = { assets: [], workspaces: [] };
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
        statusReads++;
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
      } else if (path === "/admin/ontology/extraction-batches/scope-preview") json = {count: 0};
      else if (path === "/admin/ontology/completeness")
        json = {
          project_id: project,
          policy: {},
          summary: { total_assets: 1 },
          assets: [asset],
          document_entity_queue: queue,
        };
      else if (path === "/admin/entity-types") {
        // The contract editor loads its type catalog once per session.
        if (url.searchParams.get("include_deprecated") === "false") reads++;
        json = types;
      }
      else if (path === "/admin/entity-resolution-contracts")
        json = checkReadiness && !url.searchParams.has("entity_type_name")
          ? [{ entity_type_name: "type_0", enabled: true, version: 1 }] : [];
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
        savedPayload = req.postDataJSON();
        json = { id: "policy", ...savedPayload };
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
    await page.getByRole("button", { name: "Pull from files", exact: true }).click();
    await page.getByText(asset.name, { exact: true }).first().click();
    const modal = page.getByRole("dialog");
    await modal.waitFor();
    const bounds = await modal.boundingBox();
    if (
      !bounds ||
      bounds.y < 0 ||
      bounds.y + bounds.height > 900 ||
      bounds.width > 700
    )
      throw Error("Source modal exceeds its viewport bounds");
    const configure = page.getByRole("button", {
      name: /Configure.*contract|Edit contract/i,
    });
    if (await configure.count()) await configure.click();
    else {
      await page
        .getByRole("button", { name: /Configure/i })
        .all()
        .then(async (buttons) => {
          if (buttons.length === 1) await buttons[0].click();
          else throw Error("No unique Configure control");
        });
    }
    await page
      .getByRole("dialog", { name: "Configure extraction contract" })
      .waitFor();
    await page
      .getByRole("radio", { name: /Items and links/ })
      .check();
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    if (
      !(await page
        .getByRole("button", { name: "Continue", exact: true })
        .isDisabled())
    )
      throw Error("Empty type lists implicitly allow extraction");
    await page
      .getByRole("button", { name: "Select kinds to pull" })
      .click();
    await page.getByRole("checkbox", { name: "Type 0", exact: true }).check();
    const startStatusReads = statusReads;
    const startReads = reads;
    await page.waitForTimeout(18000);
    if (
      !(await page
        .getByRole("checkbox", { name: "Type 0", exact: true })
        .isChecked())
    )
      throw Error("Background refresh erased type selection");
    if (reads !== startReads)
      throw Error(`Contract reloaded ${reads - startReads} times during polling`);
    if (statusReads <= startStatusReads)
      throw Error("No real polling occurred during the check");
    await page.setViewportSize({ width: 900, height: 480 });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const selectAll = page.getByRole("button", {
      name: "Select all",
      exact: true,
    });
    const footer = await selectAll.boundingBox();
    if (!footer || footer.y < 0 || footer.y + footer.height > 480)
      throw Error(`Select all is clipped on a short viewport: ${JSON.stringify(footer)}`);
    await selectAll.click();
    if (checkReadiness) {
      await page.getByRole("button", { name: "Clear", exact: true }).click();
      for (let i = 0; i < 4; i++) await page.getByRole("checkbox", { name: `Type ${i}`, exact: true }).check();
    }
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.keyboard.press("Escape");
    await page
      .getByRole("combobox", { name: "Link kind selection" })
      .selectOption("unbounded");
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await page.getByText(checkReadiness ? "type_3" : "type_39", { exact: false }).waitFor();
    await page
      .getByRole("button", { name: "Save contract", exact: true })
      .click();
    if (checkReadiness) {
      await page.getByText("Extraction settings saved. Setup is still incomplete.", { exact: true }).waitFor();
      for (let i = 1; i < 4; i++) await page.getByRole("button", { name: `Save and configure matching for Type ${i}`, exact: true }).waitFor();
      await page.screenshot({ path: "/tmp/lodge-contract-readiness-studio.png" });
      await page.getByRole("button", { name: "Save and configure matching for Type 2", exact: true }).click();
      const target = page.getByRole("combobox", { name: "Entity type to resolve" });
      await target.waitFor();
      if (await target.inputValue() !== "type_2") throw Error("Matching action opened the wrong type");
      await target.selectOption("*");
      if (await target.inputValue() !== "*") throw Error("Any-type matching scope was discarded");
      if (savedPayload?.metadata_json?.allowed_entity_types?.length !== 4) throw Error("Matching navigation changed the extraction scope");
      if (errors.length) throw Error(errors.join("\n"));
      console.log(JSON.stringify({ result: "PASS", origin, checkReadiness, missingTypes: 3, savedTypes: 4, matchingTarget: "type_2", anyTypeMatching: true, errors }));
      return;
    }
    await page
      .getByRole("dialog", { name: "Configure extraction contract" })
      .waitFor({ state: "hidden" });
    await page.getByText(asset.name, { exact: true }).first().click();
    if (savedPayload?.metadata_json?.allowed_entity_types?.length !== 40)
      throw Error("Saved scope omitted types");
    const layout = await page.evaluate((name) => {
      const label = [
        ...document.querySelectorAll("div.text-muted-foreground"),
      ].find((node) => node.textContent === name);
      if (!label) throw Error("Resolution label missing");
      const value = label.nextElementSibling,
        a = label.getBoundingClientRect(),
        b = value.getBoundingClientRect();
      return {
        overlap: a.right > b.left,
        overflow:
          label.scrollWidth > label.clientWidth + 1 ||
          value.scrollWidth > value.clientWidth + 1,
      };
    }, asset.entity_types[0]);
    if (layout.overlap || layout.overflow)
      throw Error("Resolution label overlaps its matching strategy");

    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Close", exact: true })
      .click();
    await page
      .getByRole("button", { name: "New extraction run", exact: true })
      .click();
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await page
      .getByText(
        "No documents have a configured, ready extraction contract in this scope. Configure a source contract before starting.",
        { exact: true },
      )
      .waitFor();
    if (
      !(await page
        .getByRole("button", { name: "Continue", exact: true })
        .isDisabled())
    )
      throw Error("Unconfigured document scope can start extraction");
    if (errors.length) throw Error(errors.join("\n"));
    console.log(
      JSON.stringify({
        result: "PASS",
        origin,
        api: "browser-intercepted fixtures; no production writes",
        reads,
        statusReads,
        savedTypes: savedPayload?.metadata_json?.allowed_entity_types?.length,
        errors,
        paths: [...paths],
      }),
    );
  } finally {
    page.off("pageerror", onError);
    await page.unroute("**/api/**");
  }
}
