// Lesson 6, Find the source of every value. EXC-1042's values came from a
// row of the Delivery exceptions table, so its trail ends at that row.

import {recordRoute} from '../lib/routes.mjs';

const RECORD = 'EXC-1042 · Battery housing';
const recordPage = recordRoute(RECORD);

const factRow = (page, label) => page.getByTestId('entity-fact-row').filter({hasText: label}).first();

// The Facts tab sits below the record's lineage; opening it scrolls it into view.
const openFacts = page => page.getByRole('tab', {name: /^Facts/}).click();

export default [
  {
    id: 'record-facts',
    persona: 'owner',
    alt: 'The EXC-1042 record on its Facts tab, each value with a chip naming where it came from.',
    route: recordPage,
    steps: ({page}) => openFacts(page),
    ready: ({page}) => factRow(page, 'Severity'),
    scrollTo: ({page}) => factRow(page, 'Severity'),
    callouts: [
      {label: 'A value', target: ({page}) => factRow(page, 'Severity')},
      {label: 'Where it came from', target: ({page}) => factRow(page, 'Severity').getByText('Delivery exceptions')},
    ],
  },
  {
    id: 'value-menu',
    persona: 'owner',
    alt: 'Right-clicking a value opens Where this value came from, with View source row, Show lineage and Why this value.',
    route: recordPage,
    steps: async ({page}) => {
      await openFacts(page);
      await factRow(page, 'Severity').click({button: 'right'});
    },
    ready: ({page}) => page.getByRole('dialog', {name: 'Where this value came from'}),
    callouts: [
      {label: 'Show lineage', target: ({page}) => page.getByRole('dialog', {name: 'Where this value came from'}).getByText('Show lineage')},
    ],
  },
  {
    id: 'source-trail',
    persona: 'owner',
    alt: 'The source trail for the severity of EXC-1042: the value, then the table row it was read from, where the value starts.',
    route: recordPage,
    steps: async ({page}) => {
      await openFacts(page);
      await factRow(page, 'Severity').click({button: 'right'});
      await page.getByRole('dialog', {name: 'Where this value came from'}).getByText('Show lineage').click();
      await page.getByText('Following the value back to its source...').waitFor({state: 'detached'});
    },
    ready: ({page}) => page.getByTestId('source-trail-row').first(),
    callouts: [
      {label: 'The table row', target: ({page}) => page.getByTestId('source-trail-row').first()},
    ],
  },
];
