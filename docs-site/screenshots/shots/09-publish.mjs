// Lesson 9, Publish and share. Shots run in file order against a freshly
// rebuilt world, so the first-publish walkthrough is still available and the
// last walkthrough shot performs the real publish that later shots show.

import {appRoute, waitForApp} from '../lib/app.mjs';

const publishButton = page => page.getByRole('button', {name: 'Publish publicly'});
const walkthrough = page => page.getByRole('dialog');

const guestsAudience = page => walkthrough(page).getByRole('radio', {name: /Guests you invite, signed in by an emailed link/});
const publishConfirm = page => walkthrough(page).getByRole('button', {name: 'Publish', exact: true});

// Opens the walkthrough and picks the guest audience, its first step.
async function openForGuests(page) {
  await waitForApp(page);
  await publishButton(page).click();
  await walkthrough(page).getByText('Who can use it').first().waitFor();
  await guestsAudience(page).click();
}

async function continueTo(page, stepLabel) {
  for (let attempt = 0; attempt < 6; attempt += 1) {
    if (await walkthrough(page).getByText(new RegExp(`^${stepLabel} · `)).isVisible()) return;
    await walkthrough(page).getByRole('button', {name: 'Continue'}).click();
  }
  throw new Error(`The publish walkthrough never reached "${stepLabel}"`);
}

// Saves the app once more after publishing, the way an editor's next change
// would, so the public link now serves an older revision than the saved one.
// A CSS comment changes nothing a visitor sees.
async function saveNewRevision(page, world) {
  const url = new URL(`/api/app-workspaces/${world.appWorkspaceId}`, world.appUrl).href;
  const current = await page.request.get(url);
  if (!current.ok()) throw new Error(`Reading the app failed: HTTP ${current.status()}`);
  const app = await current.json();
  const styles = app.source_files['src/styles.css'];
  if (styles === undefined) throw new Error('The app has no src/styles.css to save again');
  const saved = await page.request.patch(url, {
    data: {
      expected_revision: app.revision,
      files_upsert: {'src/styles.css': `${styles}\n/* Saved again after publishing. */\n`},
    },
  });
  if (!saved.ok()) throw new Error(`Saving the app failed: HTTP ${saved.status()} ${await saved.text()}`);
}

export default [
  {
    id: 'publish-control',
    persona: 'owner',
    alt: 'The Logistics Control app workbench with the Publish publicly button in its toolbar.',
    route: appRoute,
    steps: async ({page}) => waitForApp(page),
    ready: ({page}) => publishButton(page),
    callouts: [{label: 'Publish publicly', target: ({page}) => publishButton(page)}],
  },
  {
    id: 'publish-who-can-use-it',
    persona: 'owner',
    alt: 'The Publish Logistics Control walkthrough on its first step, Who can use it, with Guests you invite selected.',
    route: appRoute,
    steps: async ({page}) => openForGuests(page),
    ready: ({page}) => walkthrough(page).getByRole('radio', {name: /Guests you invite/, checked: true}),
    callouts: [
      {label: 'Guests you invite', target: ({page}) => guestsAudience(page)},
      {label: 'Continue', target: ({page}) => walkthrough(page).getByRole('button', {name: 'Continue'})},
    ],
  },
  {
    id: 'publish-visitors-can-see',
    persona: 'owner',
    alt: 'The What visitors can see step: guests read the project as a viewer with no clearances, cannot see restricted data, and visits count toward the allowance.',
    route: appRoute,
    steps: async ({page}) => {
      await openForGuests(page);
      await continueTo(page, 'What visitors can see');
    },
    ready: ({page}) => walkthrough(page).getByText("The app reads this project's data as a viewer with no clearances:"),
    callouts: [
      {label: 'As a viewer with no clearances', target: ({page}) => walkthrough(page).getByText("The app reads this project's data as a viewer with no clearances:")},
    ],
  },
  {
    id: 'publish-source-projects',
    persona: 'owner',
    alt: 'The Source projects step, offering Carrier contracts as another project the app may read once that project approves it.',
    route: appRoute,
    steps: async ({page}) => {
      await openForGuests(page);
      await continueTo(page, 'Source projects');
    },
    ready: ({page}) => walkthrough(page).getByRole('checkbox', {name: /Carrier contracts/}),
    callouts: [
      {label: 'Another project', target: ({page}) => walkthrough(page).getByRole('checkbox', {name: /Carrier contracts/})},
    ],
  },
  {
    id: 'publish-review',
    persona: 'owner',
    alt: 'The Review step of the publish walkthrough, which names the saved revision that will be published.',
    route: appRoute,
    steps: async ({page}) => {
      await openForGuests(page);
      await continueTo(page, 'Review');
    },
    ready: ({page}) => publishConfirm(page),
    callouts: [{label: 'Publish', target: ({page}) => publishConfirm(page)}],
  },
  {
    id: 'public-link',
    persona: 'owner',
    alt: 'The Public link dialog after publishing, with the link, its revision, and the Change access, Revoke and Republish buttons.',
    route: appRoute,
    steps: async ({page, world}) => {
      await openForGuests(page);
      await continueTo(page, 'Review');
      await publishConfirm(page).click();
      await page.getByRole('button', {name: 'Public link'}).waitFor({timeout: 120_000});
      await page.getByRole('button', {name: 'Public link'}).click();
      // Later shots open the published app as an outside visitor.
      world.publicLink = (await walkthrough(page).locator('code').first().textContent()).trim();
    },
    ready: ({page}) => walkthrough(page).getByRole('button', {name: 'Copy link'}),
    callouts: [
      {label: 'Copy link', target: ({page}) => walkthrough(page).getByRole('button', {name: 'Copy link'})},
      {label: 'Change access', target: ({page}) => walkthrough(page).getByRole('button', {name: 'Change access'})},
      {label: 'Revoke', target: ({page}) => walkthrough(page).getByRole('button', {name: 'Revoke'})},
    ],
  },
  {
    id: 'public-link-stale',
    persona: 'owner',
    alt: 'The Public link dialog after the app was saved again: it says the saved app is at a newer revision and offers to republish it.',
    route: appRoute,
    steps: async ({page, world}) => {
      await saveNewRevision(page, world);
      await waitForApp(page);
      await page.getByRole('button', {name: 'Public link'}).click();
    },
    ready: ({page}) => walkthrough(page).getByText(/^The saved app is at revision \d+\. Republish to serve it\.$/),
    callouts: [
      {label: 'Newer saved revision', target: ({page}) => walkthrough(page).getByText(/^The saved app is at revision \d+/)},
      {label: 'Republish', target: ({page}) => walkthrough(page).getByRole('button', {name: /^Republish revision \d+$/})},
    ],
  },
  {
    id: 'guest-sign-in',
    persona: 'anonymous',
    alt: 'The published app opened by someone outside the organization, asking them to sign in before it shows any data.',
    route: ({world}) => {
      if (!world.publicLink) throw new Error('public-link must run first to publish the app');
      return new URL(world.publicLink).pathname;
    },
    ready: ({page}) => page.getByText('Sign in to use this app.'),
  },
];
