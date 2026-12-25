// Lesson 8, Build an app. These shots press the app's own buttons: reroute
// EXC-1042 through El Paso, then restore the original route, so the world is
// back where it started for lesson 9 and the history shows both runs.

import {appRoute, frameText, waitForApp} from '../lib/app.mjs';
import {studioRoute} from '../lib/routes.mjs';

const PREVIEW = 'app-preview-host';

async function pressInApp(page, label, then) {
  const frame = await frameText(page, PREVIEW, label);
  await frame.getByRole('button', {name: label}).click();
  await frameText(page, PREVIEW, then);
}

const historyRoute = studioRoute('section=runtime&tab=operations');

export default [
  {
    id: 'app-workbench',
    persona: 'owner',
    alt: 'The Logistics Control app in its workbench: the running preview with the route alert queue and map, and Edit and Run in the toolbar.',
    route: appRoute,
    steps: async ({page}) => waitForApp(page),
    ready: ({page}) => page.getByRole('button', {name: 'Edit'}),
    callouts: [
      {label: 'Edit the source', target: ({page}) => page.getByRole('button', {name: 'Edit'})},
      {label: 'Run', target: ({page}) => page.getByRole('button', {name: /^(Re)?run$/})},
    ],
  },
  {
    id: 'app-rerouted',
    persona: 'owner',
    alt: 'The app after Reroute via El Paso: EXC-1042 is Investigating, the recovery route is drawn, and exposure dropped to 2,400 units.',
    route: appRoute,
    steps: async ({page}) => {
      await waitForApp(page);
      await pressInApp(page, 'Reroute via El Paso', 'Restore disrupted route');
    },
    ready: ({page}) => page.getByRole('region', {name: 'App preview'}),
  },
  {
    id: 'app-restored',
    persona: 'owner',
    alt: 'The app after Restore disrupted route: EXC-1042 is back to Needs review on its original route, with Reroute via El Paso offered again.',
    route: appRoute,
    steps: async ({page}) => {
      await waitForApp(page);
      await pressInApp(page, 'Restore disrupted route', 'Reroute via El Paso');
    },
    ready: ({page}) => page.getByRole('region', {name: 'App preview'}),
  },
  {
    id: 'operation-history',
    persona: 'owner',
    alt: 'EXC-1042 opened from the Data Map\'s work items: back to Needs review, with its history of the reroute to Investigating and the restore.',
    route: historyRoute,
    steps: async ({page}) => {
      await page.getByText('EXC-1042 · Battery housing').first().click();
    },
    ready: ({page}) => page.getByRole('dialog').getByText('History', {exact: true}),
    callouts: [
      {label: 'Lifecycle', target: ({page}) => page.getByRole('dialog').getByText('Lifecycle', {exact: true})},
      {label: 'History', target: ({page}) => page.getByRole('dialog').getByText('History', {exact: true})},
    ],
  },
];
