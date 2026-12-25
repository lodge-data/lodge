/** Explicit unbounded scope is distinct from an empty bounded selection. */
export default async function verifyExtractionScope(page) {
  const origin = process.env.EXTRACTION_CONTRACT_URL;
  if (!origin)
    throw Error("EXTRACTION_CONTRACT_URL must name the task-owned frontend");
  await page.goto(`${origin}/tests/fixtures/extraction-contract.html`);
  try {
    await page.getByRole("dialog").waitFor();
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    if (
      !(await page
        .getByRole("button", { name: "Continue", exact: true })
        .isDisabled())
    )
      throw Error("Empty bounded scope can be saved");
    await page
      .getByRole("combobox", { name: "Kind selection", exact: true })
      .selectOption("unbounded");
    await page.getByRole("button", { name: "Continue", exact: true }).click();
    await page
      .getByText("Allow any kind", { exact: true })
      .waitFor();
    await page
      .getByRole("button", { name: "Save contract", exact: true })
      .click();
    await page.waitForFunction(() => window.contractTest.saved);
    const payload = await page.evaluate(() => window.contractTest.writes[0]);
    if (
      payload.metadata_json.entity_type_scope !== "unbounded" ||
      payload.metadata_json.allowed_entity_types.length !== 0
    )
      throw Error("Unbounded opt-in was not persisted explicitly");
    await page.goto(`${origin}/tests/fixtures/extraction-contract.html`);
    await page.getByRole("dialog").waitFor();
    await page.evaluate(() => {
      window.contractTest.sourceKind = "datatable";
      window.contractTest.refresh();
    });
    await page.getByRole("combobox", {name: "How should rows become items?"}).selectOption("agent_rows");
    await page.getByRole("button", {name: "Continue", exact: true}).click();
    await page.getByRole("button", {name: "Select kinds to pull"}).click();
    await page.getByRole("checkbox", {name: "Type 0", exact: true}).check();
    await page.keyboard.press("Escape");
    await page.getByRole("button", {name: "Continue", exact: true}).click();
    await page.getByRole("button", {name: "Save contract", exact: true}).click();
    await page.waitForFunction(() => window.contractTest.saved);
    const bounded = await page.evaluate(() => window.contractTest.writes[0]);
    if (JSON.stringify(bounded.metadata_json.agent_entity_types) !== JSON.stringify(["type_0"])) throw Error("Bounded row extraction silently permits wildcard types");
    return { unboundedOptIn: true, emptyBoundedScopeBlocked: true, boundedRowAgentTypes: ["type_0"] };
  } finally {
    await page.evaluate(() => window.contractTest?.root.unmount());
  }
}
