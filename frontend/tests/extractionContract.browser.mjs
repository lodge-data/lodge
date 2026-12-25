/** Run against a task-owned Vite origin with Playwright; all API calls use fixtures. */
export default async function verifyExtractionContract(page) {
  const origin = process.env.EXTRACTION_CONTRACT_URL;
  if (!origin) throw new Error('EXTRACTION_CONTRACT_URL must name the task-owned Vite origin');
  const errors = [];
  const onError = error => errors.push(error.message);
  page.on('pageerror', onError);
  await page.goto(`${origin}/tests/fixtures/extraction-contract.html`);
  const check = (condition, message) => { if (!condition) throw new Error(message); };
  try {
    await page.getByRole('dialog').waitFor();
    await page.getByRole('radio', { name: /Disabled/ }).check();
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    check(await page.getByRole('button', { name: 'Select kinds to pull' }).isDisabled(), 'Disabled contracts allow object selection');
    check(await page.getByRole('button', { name: 'Select link kinds to pull' }).isDisabled(), 'Disabled contracts allow relationship selection');
    await page.getByRole('button', { name: 'Back', exact: true }).click();
    await page.getByRole('radio', { name: /Items and links/ }).check();
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    check(await page.getByRole('button', {name: 'Continue', exact: true}).isDisabled(), 'Empty selected-type scopes imply unbounded extraction');
    await page.getByRole('button', { name: 'Select kinds to pull' }).click();
    await page.getByRole('checkbox', { name: 'Type 0', exact: true }).check();
    for (let i = 0; i < 5; i++) await page.evaluate(async () => {
      window.contractTest.refresh();
      await new Promise(resolve => setTimeout(resolve, 30));
    });
    check(await page.getByRole('checkbox', { name: 'Type 0', exact: true }).isChecked(), 'Refresh erased the selection or unmounted the dialog');
    check(await page.evaluate(() => window.contractTest.reads) === 1, 'Parent refresh reloaded the contract');
    await page.getByRole('textbox', { name: 'Search', exact: true }).fill('Type 0');
    await page.getByRole('button', { name: 'Select all', exact: true }).focus();
    await page.keyboard.press('Enter');
    check(await page.getByRole('button', { name: 'Select all', exact: true }).isDisabled(), 'Select all did not select the complete list');
    await page.getByRole('button', { name: 'Clear', exact: true }).click();
    check(!(await page.getByRole('checkbox', { name: 'Type 0', exact: true }).isChecked()), 'Clear failed');
    await page.getByRole('button', { name: 'Select all', exact: true }).click();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Select link kinds to pull' }).click();
    await page.getByRole('button', { name: 'Select all', exact: true }).click();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    await page.getByRole('button', { name: 'Save contract', exact: true }).click();
    await page.waitForFunction(() => window.contractTest.saved);
    const saved = await page.evaluate(() => window.contractTest.writes[0]);
    check(saved.metadata_json.entity_type_scope === 'selected', 'Bounded object scope was not explicit');
    check(saved.metadata_json.relationship_type_scope === 'selected', 'Bounded relationship scope was not explicit');
    check(saved.metadata_json.allowed_entity_types.length === 40, 'Select all missed virtualized types or included a retired type');
    check(saved.metadata_json.allowed_relationship_types.length === 2, 'Relationship selection did not persist');
    check(saved.metadata_json.ontology_contract_mode === 'entities_and_relationships', 'Refresh reset extraction behavior');
    await page.evaluate(() => { window.contractTest.open = true; window.contractTest.refresh(); });
    await page.getByRole('radio', { name: /Items only/ }).waitFor();
    check(await page.getByRole('radio', { name: /Items only/ }).isChecked(), 'Reopening did not reload saved defaults');
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    await page.evaluate(() => { window.contractTest.projectId = 'project-two'; window.contractTest.refresh(); });
    await page.getByRole('radio', { name: /Items only/ }).waitFor();
    check(await page.evaluate(() => window.contractTest.reads) === 3, 'Switching projects did not load a new session');
    await page.getByRole('button', { name: 'Continue', exact: true }).click();
    await page.evaluate(() => { window.contractTest.sourceKind = 'datatable'; window.contractTest.refresh(); });
    await page.getByRole('combobox', {name: 'How should rows become items?'}).waitFor();
    check(await page.evaluate(() => window.contractTest.reads) === 4, 'Switching asset kinds with the same ID did not reload');
    for (const width of [160, 240, 320, 480]) {
      await page.evaluate(width => window.contractTest.showLayout(width), width);
      await page.waitForSelector('[data-layout]');
      const bounds = await page.evaluate(() => {
        const root = document.querySelector('[data-layout]');
        const fields = root.firstElementChild;
        const label = fields.firstElementChild.getBoundingClientRect();
        const value = fields.lastElementChild.getBoundingClientRect();
        return { overlap: label.right > value.left, overflow: [...root.querySelectorAll('*')].some(node => node.scrollWidth > node.clientWidth + 1) };
      });
      check(!bounds.overlap && !bounds.overflow, `Inspector labels overlap or overflow at pane width ${width}`);
    }
    check(errors.length === 0, `Browser errors: ${errors.join('; ')}`);
    return { refreshPreservesDraft: true, selectAllObjectTypes: 40, selectAllRelationshipTypes: 2, clearWorks: true, reopenedAndSwitchedProject: true, inspectorWidths: [160, 240, 320, 480] };
  } catch (error) {
    console.error(JSON.stringify({ errors, state: await page.evaluate(() => ({ reads: window.contractTest?.reads, open: window.contractTest?.open, text: document.body.innerText })) }));
    throw error;
  } finally {
    await page.evaluate(async () => {
      window.contractTest?.root.unmount();
      const { setApiFetchTransport } = await import('/src/api/client.ts');
      setApiFetchTransport(null);
      delete window.contractTest;
    });
    page.off('pageerror', onError);
  }
}
