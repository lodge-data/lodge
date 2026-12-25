// Lesson 3, Bring data in. The upload shots stop at the review step, so
// nothing is uploaded; the table shots open a table the starter loaded. The
// document shots need Maya's Ridgeline Freight agreement uploaded and tagged,
// so the first of them uploads and tags it through the API when it is not
// there yet. That changes the world: run
// videos/build/cleanup-lesson03.mjs before recording lesson 3's video.

import {readFileSync} from 'node:fs';
import {dirname, join} from 'node:path';
import {fileURLToPath} from 'node:url';

import {projectRoute, tableRoute} from '../lib/routes.mjs';

const FIXTURE = join(dirname(fileURLToPath(import.meta.url)), '..', 'fixtures', 'carrier-rates.csv');
const AGREEMENT_NAME = 'ridgeline-freight-agreement.pdf';
const AGREEMENT = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'videos', 'fixtures', AGREEMENT_NAME);
const AGREEMENT_TAGS = ['contract', 'Ridgeline Freight'];
const dialog = page => page.getByRole('dialog');
const library = page => page.getByRole('grid', {name: 'Library items'});
const documentRow = page => library(page).getByRole('row').filter({hasText: AGREEMENT_NAME}).filter({hasText: /chunks?$/});

// Shots get no base URL, so paths resolve against the page already open.
const at = (page, path) => new URL(path, page.url()).href;

async function json(response, what) {
  const text = await response.text();
  if (!response.ok()) throw new Error(`${what}: HTTP ${response.status()} ${text.slice(0, 300)}`);
  return text ? JSON.parse(text) : null;
}

// Reloads the Library's list in place. Navigating inside a shot's steps
// leaves aborted requests the capture's settle check waits on forever.
async function refreshLibrary(page) {
  await library(page).waitFor({timeout: 60_000});
  await page.getByRole('button', {name: 'More Library options'}).click();
  await page.getByRole('menuitem', {name: 'Refresh'}).click();
  await documentRow(page).waitFor({timeout: 60_000});
}

// Returns the agreement's document id, uploading and tagging it first when
// the world does not have it yet. Running it twice changes nothing.
async function stageAgreement(page, world) {
  const project = world.projectId;
  const listed = await json(await page.request.get(at(page, `/api/documents?project_id=${project}`)), 'list documents');
  let doc = listed.find(item => item.title === AGREEMENT_NAME);
  if (!doc) {
    const uploaded = await json(await page.request.post(at(page, '/api/documents/upload'), {
      multipart: {project_id: project, file: {name: AGREEMENT_NAME, mimeType: 'application/pdf', buffer: readFileSync(AGREEMENT)}},
    }), 'upload the agreement');
    if (!uploaded.document_id) throw new Error(`The agreement upload made no document: ${JSON.stringify(uploaded)}`);
    doc = {id: uploaded.document_id};
  }
  for (const label of AGREEMENT_TAGS) {
    const response = await page.request.post(at(page, `/api/projects/${project}/tags`), {data: {asset_kind: 'document', asset_id: doc.id, label}});
    if (response.status() !== 409) await json(response, `tag the agreement ${label}`);
  }
  return doc.id;
}

async function openUpload(page) {
  await page.getByRole('button', {name: 'New', exact: true}).click();
  await page.getByRole('menuitem', {name: /Upload files/}).click();
}

export default [
  {
    id: 'upload-choose',
    persona: 'owner',
    alt: 'The Upload files dialog on its first step, Choose files.',
    route: projectRoute('workspace'),
    steps: ({page}) => openUpload(page),
    ready: ({page}) => dialog(page).getByRole('button', {name: 'Choose or drop files'}),
    callouts: [{label: 'Choose or drop files', target: ({page}) => dialog(page).getByRole('button', {name: 'Choose or drop files'})}],
  },
  {
    id: 'upload-review',
    persona: 'owner',
    alt: 'The Review destinations step, showing carrier-rates.csv becoming a Data table in the chosen Library folder.',
    route: projectRoute('workspace'),
    steps: async ({page}) => {
      await openUpload(page);
      await dialog(page).locator('input[type=file]').setInputFiles(FIXTURE);
      await dialog(page).getByRole('button', {name: 'Continue'}).click();
    },
    ready: ({page}) => dialog(page).getByRole('button', {name: 'Upload 1 file'}),
    callouts: [
      {label: 'Becomes a Data table', target: ({page}) => dialog(page).getByText('Data table', {exact: true})},
      {label: 'Upload', target: ({page}) => dialog(page).getByRole('button', {name: 'Upload 1 file'})},
    ],
  },
  {
    id: 'table-info',
    persona: 'owner',
    alt: 'The Delivery exceptions table page scrolled to Versions, where each version lists its row count and can be previewed.',
    route: tableRoute('Delivery exceptions'),
    ready: ({page}) => page.getByRole('button', {name: 'Preview this version'}).first(),
    scrollTo: ({page}) => page.getByText('Versions', {exact: true}).first(),
    callouts: [
      {label: 'Versions', target: ({page}) => page.getByText('Versions', {exact: true}).first()},
      {label: 'Preview this version', target: ({page}) => page.getByRole('button', {name: 'Preview this version'}).first()},
    ],
  },
  {
    id: 'upload-document-review',
    persona: 'owner',
    alt: 'The Review destinations step, showing ridgeline-freight-agreement.pdf becoming a Searchable document.',
    route: projectRoute('workspace'),
    steps: async ({page}) => {
      await openUpload(page);
      await dialog(page).locator('input[type=file]').setInputFiles(AGREEMENT);
      await dialog(page).getByRole('button', {name: 'Continue'}).click();
    },
    ready: ({page}) => dialog(page).getByRole('button', {name: 'Upload 1 file'}),
    callouts: [
      {label: 'Becomes a searchable document', target: ({page}) => dialog(page).getByText('Searchable document', {exact: true})},
      {label: 'Upload', target: ({page}) => dialog(page).getByRole('button', {name: 'Upload 1 file'})},
    ],
  },
  {
    id: 'document-tags',
    persona: 'owner',
    alt: 'The Tags and note dialog for the Ridgeline Freight agreement, with the tags contract and Ridgeline Freight.',
    route: projectRoute('workspace'),
    steps: async ({page, world}) => {
      await stageAgreement(page, world);
      await refreshLibrary(page);
      await documentRow(page).hover();
      await documentRow(page).getByRole('button', {name: 'Tags and note'}).click();
    },
    ready: ({page}) => dialog(page).getByTestId('tag-chip').filter({hasText: 'Ridgeline Freight'}),
    callouts: [
      {label: 'Tags', target: ({page}) => dialog(page).getByTestId('tag-chip').first()},
      {label: 'Add a tag', target: ({page}) => dialog(page).getByTestId('tag-editor-open')},
    ],
  },
  {
    id: 'library-by-tag',
    persona: 'owner',
    alt: 'All assets and filters grouped by Tag, with the contract group holding the Ridgeline Freight agreement.',
    route: projectRoute('workspace'),
    steps: async ({page, world}) => {
      await stageAgreement(page, world);
      await library(page).waitFor({timeout: 60_000});
      await page.getByRole('button', {name: 'More Library options'}).click();
      await page.getByRole('menuitem', {name: 'All assets and filters'}).click();
      await page.getByText(/^\d+ results$/).waitFor({timeout: 60_000});
      await page.getByTestId('workspace-groupby-trigger').click();
      await page.getByRole('menuitemradio', {name: 'Tag'}).or(page.getByRole('menuitem', {name: 'Tag'})).first().click();
    },
    ready: ({page}) => page.locator('[data-group-label="contract"]'),
    callouts: [
      {label: 'Group by Tag', target: ({page}) => page.getByTestId('workspace-groupby-trigger')},
      {label: 'One group per tag', target: ({page}) => page.locator('[data-group-label="contract"]')},
    ],
  },
  {
    id: 'running-tasks',
    persona: 'owner',
    alt: 'Running tasks on Run health, with a blocked Data Map processing task first and the project\'s recent runs below.',
    route: projectRoute('workspace'),
    steps: async ({page}) => {
      await page.getByRole('button', {name: /^(Running tasks|\d+ tasks? needs? attention)$/}).click();
    },
    ready: ({page}) => dialog(page).locator('section[aria-labelledby="run-attention-active"]'),
    callouts: [
      {label: 'Needs attention', target: ({page}) => dialog(page).locator('section[aria-labelledby="run-attention-active"]')},
      {label: 'Tabs', target: ({page}) => dialog(page).getByRole('tablist').first()},
    ],
  },
  {
    id: 'document-activity',
    persona: 'owner',
    alt: 'The Ridgeline Freight agreement\'s Activity, listing that Maya tagged it contract and Ridgeline Freight.',
    route: projectRoute('workspace'),
    steps: async ({page, world}) => {
      await stageAgreement(page, world);
      await refreshLibrary(page);
      await documentRow(page).click();
      await page.getByRole('button', {name: 'View details'}).click();
      await page.getByRole('button', {name: 'Full details'}).click();
      await page.getByText('Original PDF', {exact: true}).waitFor({timeout: 60_000});
      await page.getByRole('button', {name: /^Asset tools/}).click();
      await page.getByRole('button', {name: /^Activity/}).click();
    },
    ready: ({page}) => page.getByTestId('asset-activity-row').filter({hasText: 'tagged document "Ridgeline Freight"'}).first(),
    callouts: [
      {label: 'Activity', target: ({page}) => page.getByTestId('asset-activity-row').first().locator('xpath=..')},
    ],
  },
];
