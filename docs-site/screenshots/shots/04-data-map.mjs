// Lesson 4, Model it: the Data Map. The starter mapped its four tables into
// records, so the kinds, the mappings and the linked records already exist.

import {recordRoute, studioRoute, tableRoute} from '../lib/routes.mjs';

export default [
  {
    id: 'data-map-kinds',
    persona: 'owner',
    alt: 'The Data Map Blueprint listing the kinds of record in Supply operations: Supplier, Facility and Shipment as real-world kinds, Delivery exception as a work kind.',
    route: studioRoute('section=schema&tab=entity-types'),
    ready: ({page}) => page.getByText('Work kinds').first(),
    callouts: [
      {label: 'Real-world kinds', target: ({page}) => page.getByText('Real-world kinds').first()},
      {label: 'Work kinds', target: ({page}) => page.getByText('Work kinds').first()},
      {label: 'New kind', target: ({page}) => page.getByRole('button', {name: 'New kind'})},
    ],
  },
  {
    id: 'kind-details',
    persona: 'owner',
    alt: 'The Delivery exception kind open in the Blueprint, listing its details, each with a type and marked static or changes over time.',
    route: studioRoute('section=schema&tab=entity-types&entity_type=delivery_exception'),
    ready: ({page}) => page.getByRole('dialog').getByText('Details', {exact: true}),
    callouts: [
      {label: 'Details', target: ({page}) => page.getByRole('dialog').getByText('Details', {exact: true})},
      {label: 'Static or dated', target: ({page}) => page.getByRole('dialog').getByText('static', {exact: true}).first()},
    ],
  },
  {
    id: 'table-mapping',
    persona: 'owner',
    alt: 'The Suppliers table page: 4 rows, its active mapping to the Supplier kind, and the lineage from the table to the four Supplier records it produces.',
    route: tableRoute('Suppliers'),
    steps: async ({page}) => {
      await page.getByText('Ontology mapping', {exact: true}).click();
    },
    ready: ({page}) => page.getByText(/^1 active mapping can materialize/),
    callouts: [
      {label: 'Active mapping', target: ({page}) => page.getByText(/^1 active mapping can materialize/)},
      {label: 'Lineage', target: ({page}) => page.getByRole('button', {name: 'Lineage', exact: true}).first()},
    ],
  },
  {
    id: 'record-relationships',
    persona: 'owner',
    alt: 'The record for delivery exception EXC-1042, Battery housing, on its Relationships tab, linked to its supplier, facility and shipment.',
    route: recordRoute('EXC-1042 · Battery housing'),
    steps: async ({page}) => {
      await page.getByRole('tab', {name: /Relationships/}).click();
    },
    ready: ({page}) => page.getByText('Northstar Components').first(),
    callouts: [
      {label: 'Relationships', target: ({page}) => page.getByRole('tab', {name: /Relationships/})},
      {label: 'Linked supplier', target: ({page}) => page.getByText('Northstar Components').first()},
    ],
  },
];
