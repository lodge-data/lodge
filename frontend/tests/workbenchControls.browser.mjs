/** Verify real Access editors, account settings, previews and workspace layout. */
export default async function verifyWorkbenchControls(page) {
  const base =
    page.url().split("/tests/")[0] + "/tests/fixtures/workbench-controls.html";
  await page.goto(base);
  const measured = page.getByRole("combobox", {
    name: "Measured property",
    exact: true,
  });
  await measured.click();
  await page.getByRole("option", { name: /^Score\s*score$/ }).click();
  if ((await measured.inputValue()) !== "score")
    throw new Error("Measured property choice was lost");
  const identifier = page
    .getByRole("combobox", { name: "Individual identifier", exact: true })
    .first();
  await identifier.fill("ath");
  await page
    .getByRole("option", { name: /^Athlete identifier\s*athlete_id$/ })
    .click();
  await page
    .getByRole("combobox", { name: "Grouping property", exact: true })
    .click();
  await page.getByRole("option", { name: "team", exact: true }).click();
  await page
    .getByRole("button", { name: "Remove team", exact: true })
    .waitFor();
  await measured.fill("future_metric");
  await measured.press("Tab");
  if ((await measured.inputValue()) !== "future_metric")
    throw new Error("Manual names must remain available");
  await page.getByRole("textbox", { name: "Source name", exact: true }).focus();
  await page.getByRole("button", { name: "Scores", exact: true }).click();
  await page.getByRole("button", { name: "accounts", exact: true }).click();
  await page
    .getByRole("button", { name: "Update credentials", exact: true })
    .click();
  await page
    .getByLabel("API key or token", { exact: false })
    .fill("browser-example-replacement");
  await page
    .getByRole("button", { name: "Save and test", exact: true })
    .click();
  await page
    .getByText("Saved. The connection works.", { exact: true })
    .waitFor();
  const saved = await page.evaluate(() =>
    window.verification.requests.some(
      (item) =>
        item.path.includes(
          "/connectors/accounts/account/credentials?project_id=project",
        ) && item.body,
    ),
  );
  if (!saved)
    throw new Error("Account credentials did not use the account endpoint");
  await page.addInitScript(() => {
    window.chatWidths = [];
    const start = performance.now();
    const sample = () => {
      const chat = document.querySelector("[data-chat]");
      if (chat) window.chatWidths.push(chat.getBoundingClientRect().width);
      if (performance.now() - start < 3500) requestAnimationFrame(sample);
    };
    requestAnimationFrame(sample);
  });
  await page.goto(`${base}?case=workflow`);
  await page.waitForFunction(
    () => document.querySelectorAll(".react-flow__edge").length === 16,
  );
  const layout = await page.evaluate(() => ({
    nodes: document.querySelectorAll(".react-flow__node").length,
    edges: document.querySelectorAll(".react-flow__edge").length,
    samples: window.chatWidths.length,
    maximumChatWidth: Math.max(...window.chatWidths),
  }));
  if (layout.maximumChatWidth > 1)
    throw new Error(`Chat flashed during launch: ${JSON.stringify(layout)}`);
  const starts = page.getByTestId("pipeline-trigger-node");
  if ((await starts.count()) !== 9 || layout.nodes !== 17)
    throw Error("Equivalent start conditions were not grouped");
  await page.getByRole("button", { name: /interval 0.*Disabled/ }).click();
  if (
    (await page.evaluate(() => window.verification.selectedTrigger)) !==
    "interval-0"
  )
    throw Error("The disabled schedule cannot be edited independently");
  await page
    .getByRole("button", { name: "Delivered scores", exact: true })
    .click();
  await page
    .getByRole("dialog", { name: "Delivered scores", exact: true })
    .waitFor();
  await page.waitForFunction(() =>
    window.verification.requests.some(
      (item) =>
        item.path ===
        "/admin/pipelines/runs/producing-run/nodes/ingest-0/outputs/1/download?format=json&inline=true",
    ),
  );
  await page
    .getByRole("tablist", { name: "Sheet tabs", exact: true })
    .waitFor();
  const download = page.getByRole("link", {
    name: "Download JSON",
    exact: true,
  });
  if (
    !(await download.getAttribute("href")).includes(
      "/producing-run/nodes/ingest-0/outputs/1/",
    )
  ) {
    throw new Error("Downloads must address the producing output");
  }
  await page.goto(`${base}?case=workflow&roots=1`);
  await page.waitForFunction(
    () => document.querySelectorAll(".react-flow__edge").length === 1,
  );
  if (
    (await page.locator(".react-flow__node").count()) !== 2 ||
    (await page.getByTestId("pipeline-trigger-node").count()) !== 1
  )
    throw Error("One step still has duplicate start nodes");
  if (
    (await page
      .getByTestId("pipeline-trigger-node")
      .getByRole("button")
      .count()) !== 3
  )
    throw Error("A start condition disappeared from the grouped block");
  const conditions = page.getByTestId("pipeline-trigger-node");
  await conditions
    .getByText("Start conditions", { exact: true })
    .click({ button: "right" });
  const menu = page.getByRole("menu");
  await menu.waitFor();
  if ((await menu.getByRole("menuitem").count()) !== 3)
    throw Error("Grouped condition settings are missing");
  await menu.getByRole("menuitem", { name: "interval 0", exact: true }).click();
  const bounds = await conditions
    .getByText("Start conditions", { exact: true })
    .boundingBox();
  await page.mouse.move(bounds.x + 50, bounds.y + 15);
  await page.mouse.down();
  await page.mouse.move(bounds.x + 85, bounds.y + 50, { steps: 12 });
  await page.mouse.up();
  await page.waitForFunction(() =>
    window.verification.requests.some(
      (request) =>
        request.path === "/admin/pipelines/definitions/definition" &&
        request.body?.triggers,
    ),
  );
  const writes = await page.evaluate(() =>
    window.verification.requests.filter(
      (request) =>
        request.path === "/admin/pipelines/definitions/definition" &&
        request.body?.triggers,
    ),
  );
  if (
    writes.length !== 1 ||
    writes[0].body.triggers.length !== 3 ||
    new Set(
      writes[0].body.triggers.map((trigger) =>
        JSON.stringify(trigger.config.canvas_position),
      ),
    ).size !== 1
  )
    throw Error("Moving a group did not save every condition atomically");
  return {
    ...layout,
    accountCredentialsSaved: saved,
    tablePreviewLoaded: true,
    singleStep: "three conditions, one block, one line",
  };
}
