/** Verify the real asset pages with deterministic API fixtures at full and split widths. */
export default async function verifyAssetInfoLayout(page, baseUrl) {
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const columns = ['symbol', 'date', 'open', 'high', 'low', 'close', 'volume'];
  const requests = [];
  await page.route(url => url.pathname.startsWith('/api/'), async route => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace('/api', '');
    requests.push(path);
    if (path.endsWith('/original')) {
      await route.fulfill({status: 204});
      return;
    }
    let json = [];
    if (path === '/tables/table') json = {id: 'table', project_id: 'project', display_name: 'Market history', columns: columns.map(name => ({name, type: name === 'symbol' || name === 'date' ? 'TEXT' : 'DOUBLE PRECISION'})), row_count: 259, source_filename: 'market-history.csv', connector_config_id: null, status: 'ready'};
    else if (path.endsWith('/preview')) json = {columns, rows: Array.from({length: 25}, (_, i) => ({symbol: 'ABC', date: '2026-10-15', open: 3.85999985095825, high: 3.88, low: 3.8, close: 3.86, volume: i})), total_rows: 259, offset: 0, has_more: true};
    else if (path === '/documents/document') json = {id: 'document', project_id: 'project', title: 'Budget overview.pdf', mime_type: 'application/pdf', source_path: 'Budget overview.pdf', chunk_count: 12, processing_status: 'processed', has_original_blob: page.url().includes('pdf=1'), connector_config_id: null, deleted_at: null};
    else if (path.endsWith('/chunks')) json = Array.from({length: 12}, (_, i) => ({id: String(i), chunk_index: i, content: `Section ${i + 1}\nBudget priorities and operating plans\nPersonnel and equipment requirements are reviewed against available funding.`}));
    else if (path.endsWith('/versions')) json = [{id: 'version', version_number: 1, label: 'processed', created_at: '2026-10-14T12:00:00Z'}];
    else if (path.includes('lineage')) json = {nodes: [], edges: [], citations: []};
    else if (path.endsWith('/schema-history')) json = {snapshots: []};
    else if (path.includes('quality')) json = {rules: [], results: []};
    else if (path.includes('glossary')) json = {terms: [], assignments: []};
    await route.fulfill({json});
  });
  for (const width of [1440, 720, 480]) {
    await page.setViewportSize({width, height: 1000});
    for (const view of ['table', 'document', 'transforms']) {
      await page.goto(`${baseUrl}/tests/fixtures/asset-info-layout.html?view=${view}`);
      if (view === 'table') {
        await page.getByRole('heading', {name: 'Details', exact: true}).waitFor();
        await page.getByTestId('datatable-info-workbench').waitFor();
        if (await page.getByTestId('table-rows-preview-scroll').count()) throw new Error('Rows were embedded on the info page');
        if (await page.getByRole('textbox', {name: 'Find a column'}).count()) throw new Error('Schema was embedded on the info page');
        if (requests.some(path => path.endsWith('/preview') || path.endsWith('/schema-history'))) throw new Error('Hidden table content loaded eagerly');
        await page.getByTestId('open-in-spreadsheet').waitFor();
      } else if (view === 'document') {
        await page.getByTestId('version-history-list').waitFor();
        if (await page.getByTestId('document-body').count() || await page.locator('iframe').count()) throw new Error('Document content was embedded on the info page');
        if (requests.some(path => path.endsWith('/chunks') || path.endsWith('/original'))) throw new Error('Document contents loaded eagerly');
        await page.getByRole('button', {name: 'Open editor', exact: true}).waitFor();
      } else {
        await page.getByTestId('transforms-empty').waitFor();
        await page.getByTestId('browse-templates-btn').focus();
        await page.getByRole('tooltip').waitFor();
        if ((await page.getByTestId('transforms-empty').innerText()).includes('yet.Browse')) throw new Error('Empty-state spacing is broken');
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
      if (overflow) throw new Error(`${view} overflows at ${width}px`);
      await page.screenshot({path: `../${view}-${width}.png`, fullPage: true});
    }
  }
  await page.goto(`${baseUrl}/tests/fixtures/asset-info-layout.html?view=document&pdf=1`);
  const pdf = page.locator('iframe[title="Budget overview.pdf original PDF"]');
  await pdf.waitFor();
  if (await pdf.getAttribute('src') !== '/api/documents/document/original') throw new Error('Stored PDF embed is missing');
  await page.goto(`${baseUrl}/tests/fixtures/asset-info-layout.html?view=document&citation=1`);
  await page.getByRole('dialog', {name: 'Document text'}).waitFor();
  await page.getByTestId('document-body').waitFor();
  await page.getByTestId('document-paragraph').nth(2).waitFor();
  await page.getByRole('button', {name: 'Close', exact: true}).click();
  await page.getByRole('dialog').waitFor({state: 'detached'});
  if (errors.length) throw new Error(errors.join('\n'));
  return {result: 'Table, document and transforms pages passed at 1440px, 720px and 480px; no inline data or extracted text; stored PDF preserved; citation reader opens explicitly', errors};
}
