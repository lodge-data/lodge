// Lesson 5, Change safely. stage_scenes.py gave Theo the branch "Reroute El
// Paso shipments": one change committed, one still open. The merge shot stops
// at the confirmation, so Main is unchanged for later lessons.

import {projectRoute} from '../lib/routes.mjs';

const BRANCH = 'Reroute El Paso shipments';
const branchesRoute = projectRoute('branches');

async function inspectBranch(page) {
  await page.getByRole('button', {name: new RegExp(BRANCH)}).first().click();
  await page.getByText(`Inspecting ${BRANCH}`).waitFor();
  await page.getByText('Loading changes…').waitFor({state: 'detached'});
}

export default [
  {
    id: 'branch-switcher',
    persona: 'editor',
    alt: 'The Project version menu open on Main, listing Theo\'s branch Reroute El Paso shipments and Review branches.',
    route: projectRoute('workspace'),
    steps: async ({page}) => {
      await page.getByRole('button', {name: 'Main project'}).click();
    },
    ready: ({page}) => page.getByText('Project version'),
    callouts: [
      {label: 'Main', target: ({page}) => page.getByRole('menuitem', {name: /^Main/})},
      {label: 'Theo\'s branch', target: ({page}) => page.getByRole('menuitem', {name: new RegExp(BRANCH)})},
    ],
  },
  {
    id: 'branch-changes',
    persona: 'editor',
    alt: 'The Branches page inspecting Reroute El Paso shipments, with the committed EXC-1042 change and the open EXC-1064 change.',
    route: branchesRoute,
    steps: ({page}) => inspectBranch(page),
    ready: ({page}) => page.getByRole('button', {name: 'Check & merge'}),
    callouts: [
      {label: 'Committed', target: ({page}) => page.getByRole('button', {name: /EXC-1042/}).first()},
      {label: 'Not committed yet', target: ({page}) => page.getByRole('button', {name: /EXC-1064/}).first()},
      {label: 'Check & merge', target: ({page}) => page.getByRole('button', {name: 'Check & merge'})},
    ],
  },
  {
    id: 'merge-confirm',
    persona: 'editor',
    alt: 'The confirmation before merging: Lodge checks the branch\'s latest commit and merges it into Main, keeping the branch for inspection.',
    route: branchesRoute,
    steps: async ({page}) => {
      await inspectBranch(page);
      await page.getByRole('button', {name: 'Check & merge'}).click();
    },
    ready: ({page}) => page.getByRole('alertdialog'),
    callouts: [
      {label: 'Check & merge', target: ({page}) => page.getByRole('alertdialog').getByRole('button', {name: /Check & merge|Merge/})},
    ],
  },
];
