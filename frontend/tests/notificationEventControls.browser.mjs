import assert from "node:assert/strict";

export default async function verifyNotificationEventControls(page, baseUrl) {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let preferences = {
    mention_notifications_enabled: false,
    muted_categories: [],
    muted_events: [],
  };
  const original = {
    include: ["ontology.*"],
    exclude: ["ontology.contract_incomplete"],
    custom_metadata: "keep",
  };
  const rows = [
    {
      id: "self-sub",
      project_id: "project",
      delivery: "in_app",
      asset_id: null,
      asset_kind: null,
      paused_at: null,
      verb_patterns: structuredClone(original),
    },
  ];
  const adminRows = [{ ...rows[0], id: "admin-sub" }];
  const events = [
    {
      value: "ontology.contract_incomplete",
      label: "Ontology contract incomplete",
      category: "ontology",
      description: "Needs configuration",
    },
    {
      value: "ontology.resolution_needs_review",
      label: "Resolution needs review",
      category: "ontology",
      description: "Review decisions",
    },
    {
      value: "entity.deleted",
      label: "Entity deleted",
      category: "ontology",
      description: "Deleted",
    },
    {
      value: "asset.created",
      label: "Asset created",
      category: "asset",
      description: "Created",
    },
  ];
  let failSave = false;
  let holdSave = false;
  let releaseSave;
  let lastWrite;
  let writes = 0;
  await page.route(
    (url) => url.pathname.startsWith("/api/"),
    async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path === "/api/projects")
        return route.fulfill({
          json: [{ id: "project", name: "Test project" }],
        });
      if (path.endsWith("/event-types")) return route.fulfill({ json: events });
      if (path.endsWith("/notification-preferences")) {
        if (request.method() === "GET")
          return route.fulfill({ json: preferences });
        writes++;
        lastWrite = { path, body: request.postDataJSON() };
        if (holdSave)
          await new Promise((resolve) => {
            releaseSave = resolve;
          });
        if (failSave)
          return route.fulfill({
            status: 503,
            json: { detail: "Save unavailable" },
          });
        preferences = { ...preferences, ...lastWrite.body };
        return route.fulfill({ json: preferences });
      }
      const list = path.includes("/admin/users/") ? adminRows : rows;
      if (request.method() === "GET" && path.endsWith("/subscriptions"))
        return route.fulfill({ json: list });
      if (request.method() === "PATCH") {
        lastWrite = { path, body: request.postDataJSON() };
        if (failSave)
          return route.fulfill({
            status: 503,
            json: { detail: "Save unavailable" },
          });
        const row = list.find((item) => path.endsWith(`/${item.id}`));
        Object.assign(row, lastWrite.body);
        return route.fulfill({ json: row });
      }
      if (request.method() === "POST" && path.endsWith("/subscriptions")) {
        const row = {
          id: "new-sub",
          paused_at: null,
          ...request.postDataJSON(),
        };
        list.push(row);
        lastWrite = { path, body: request.postDataJSON() };
        return route.fulfill({ json: row });
      }
      return route.fulfill({ json: [] });
    },
  );
  await page.goto(`${baseUrl}/tests/fixtures/notification-event-controls.html`);
  const account = () =>
    page.getByRole("region", { name: "Notifications across all projects" });
  const topic = () =>
    account().getByRole("checkbox", { name: "Ontology", exact: true });
  const save = () =>
    account().getByRole("button", {
      name: "Save notification settings",
      exact: true,
    });
  await topic().waitFor();
  assert.equal(await page.getByRole("dialog").count(), 0);
  assert.equal(
    await account()
      .getByText("Ontology contract incomplete", { exact: true })
      .isVisible(),
    false,
  );
  await topic().uncheck();
  await account().getByText("Unsaved changes", { exact: true }).waitFor();
  holdSave = true;
  await save().click();
  await page.waitForFunction(() =>
    [...document.querySelectorAll('[role="status"]')].some(
      (node) => node.textContent === "Saving…",
    ),
  );
  assert.equal(await save().isDisabled(), true);
  assert.equal(await topic().isDisabled(), true);
  assert.equal(writes, 1);
  holdSave = false;
  releaseSave();
  await account().getByText("Saved", { exact: true }).waitFor();
  assert.deepEqual(preferences.muted_categories, ["ontology"]);
  assert.equal(preferences.mention_notifications_enabled, false);
  await page.reload();
  await topic().waitFor();
  assert.equal(await topic().isChecked(), false);
  await topic().check();
  failSave = true;
  await save().click();
  await account().getByRole("alert").waitFor();
  assert.equal(await topic().isChecked(), true);
  assert.deepEqual(preferences.muted_categories, ["ontology"]);
  failSave = false;
  await save().click();
  await account().getByText("Saved", { exact: true }).waitFor();
  assert.deepEqual(preferences.muted_categories, []);
  // Individual events are optional details, without a modal or activity selector.
  const ontologyGroup = account()
    .locator("fieldset > div")
    .filter({
      has: page.getByRole("checkbox", { name: "Ontology", exact: true }),
    });
  await ontologyGroup.locator("summary").click();
  await ontologyGroup
    .getByRole("checkbox", {
      name: "Ontology contract incomplete",
      exact: true,
    })
    .uncheck();
  await save().click();
  await account().getByText("Saved", { exact: true }).waitFor();
  assert.deepEqual(preferences.muted_events, ["ontology.contract_incomplete"]);
  // Existing project subscriptions have direct, inline editing.
  const row = () => page.getByTestId("sub-row-self-sub");
  await row().getByRole("button", { name: "Edit", exact: true }).click();
  const editor = () => page.getByRole("region", { name: "Edit subscription" });
  assert.equal(await page.getByRole("dialog").count(), 0);
  const mute = () =>
    editor()
      .locator("section")
      .filter({
        has: page.getByRole("heading", { name: "Mute", exact: true }),
      });
  await mute().getByRole("checkbox", { name: "Ontology", exact: true }).check();
  await editor()
    .getByRole("button", { name: "Save subscription", exact: true })
    .click();
  await editor().waitFor({ state: "hidden" });
  assert.deepEqual(rows[0].verb_patterns, {
    ...original,
    exclude: ["ontology.contract_incomplete", "ontology.*"],
  });
  await page.reload();
  await row().getByRole("button", { name: "Edit", exact: true }).click();
  assert.equal(
    await mute()
      .getByRole("checkbox", { name: "Ontology", exact: true })
      .isChecked(),
    true,
  );
  await mute()
    .getByRole("checkbox", { name: "Ontology", exact: true })
    .uncheck();
  await editor().getByRole("button", { name: "Cancel", exact: true }).click();
  assert.equal(rows[0].verb_patterns.exclude.includes("ontology.*"), true);
  // A new subscription is configured in the page, and can immediately be edited again.
  await page.getByText("Add project subscription", { exact: true }).click();
  await page.getByTestId("sub-delivery").selectOption("email");
  await page.getByTestId("sub-submit").click();
  await page.getByTestId("sub-row-new-sub").waitFor();
  await page
    .getByTestId("sub-row-new-sub")
    .getByRole("button", { name: "Edit", exact: true })
    .click();
  await editor().getByRole("button", { name: "Cancel", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 750 });
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
  );
  await page.getByRole("button", { name: "Switch subscription owner" }).click();
  await page
    .getByTestId("sub-row-admin-sub")
    .getByRole("button", { name: "Edit", exact: true })
    .click();
  await mute().getByRole("checkbox", { name: "Ontology", exact: true }).check();
  await editor()
    .getByRole("button", { name: "Save subscription", exact: true })
    .click();
  await editor().waitFor({ state: "hidden" });
  assert.equal(
    lastWrite.path,
    "/api/admin/users/other-user/subscriptions/admin-sub",
  );
  assert.deepEqual(errors, []);
  return {
    passed: true,
    checks: [
      "account-wide topic controls",
      "collapsed individual events",
      "explicit unsaved/saved state",
      "pending write lock",
      "reload persistence",
      "failed save retains draft",
      "retry",
      "individual event mute",
      "inline subscription editing",
      "project-save persistence",
      "cancel",
      "create and re-edit",
      "390px layout",
      "admin endpoint",
    ],
  };
}
