// Lesson 10, Decide who sees what. Runs after 09-publish, so the app is
// already published for guests signed in by an emailed link.

import {projectRoute} from '../lib/routes.mjs';

const dialog = page => page.getByRole('dialog');

const CHANGE = 'Let Rosa Diaz edit Supply operations';
const accessTab = tab => ({world}) => `/admin/access-control?project=${world.projectId}&tab=${tab}`;
const accessChanges = page => page.getByRole('region', {name: 'Access changes'});

export default [
  {
    id: 'project-members',
    persona: 'owner',
    alt: 'The Project members page listing Maya Chen as owner, Theo Park as editor and Rosa Diaz as viewer.',
    route: projectRoute('members'),
    ready: ({page}) => page.getByRole('cell', {name: 'Rosa Diaz'}).first(),
    callouts: [{label: 'Add member', target: ({page}) => page.getByRole('button', {name: 'Add member'})}],
  },
  {
    id: 'add-member',
    persona: 'owner',
    alt: 'The Add member dialog with a search box for a name or email and a Role choice.',
    route: projectRoute('members'),
    steps: async ({page}) => {
      await page.getByRole('button', {name: 'Add member'}).click();
    },
    ready: ({page}) => dialog(page).getByPlaceholder('Search by name, or enter an email to invite'),
    callouts: [
      {label: 'Name or email', target: ({page}) => dialog(page).getByPlaceholder('Search by name, or enter an email to invite')},
    ],
  },
  {
    id: 'admin-guests',
    persona: 'owner',
    alt: 'Admin, Guests, listing Jordan Lee from an outside carrier as an invited guest.',
    route: () => '/admin/guests',
    ready: ({page}) => page.getByText('Jordan Lee').first(),
    callouts: [{label: 'Invite guest', target: ({page}) => page.getByRole('button', {name: 'Invite guest'})}],
  },
  {
    id: 'invite-guest',
    persona: 'owner',
    alt: 'The Invite guest form with Email, Name, and the app to email a sign-in link for.',
    route: () => '/admin/guests',
    steps: async ({page}) => {
      await page.getByRole('button', {name: 'Invite guest'}).click();
    },
    ready: ({page}) => dialog(page).getByLabel('Email', {exact: true}),
    callouts: [
      {label: 'Email', target: ({page}) => dialog(page).getByLabel('Email', {exact: true})},
      {label: 'Email a sign-in link for', target: ({page}) => dialog(page).getByText('Email a sign-in link for')},
    ],
  },
  {
    id: 'guest-inspector',
    persona: 'owner',
    alt: 'Jordan Lee opened from Admin, Guests: invited and never signed in, with buttons to send a sign-in link or suspend the guest.',
    route: () => '/admin/guests',
    steps: async ({page}) => {
      await page.getByRole('button', {name: /Jordan Lee/}).first().click();
    },
    ready: ({page}) => page.getByRole('button', {name: 'Suspend guest'}),
    callouts: [
      {label: 'Send sign-in link', target: ({page}) => page.getByRole('button', {name: 'Send sign-in link'})},
      {label: 'Suspend guest', target: ({page}) => page.getByRole('button', {name: 'Suspend guest'})},
    ],
  },
  {
    id: 'access-change-review',
    persona: 'owner',
    alt: 'Access control on Who sees what: the change an AI drafted, Let Rosa Diaz edit Supply operations, waiting for approval with who it affects and Approve or Reject.',
    route: accessTab('who-sees-what'),
    steps: async ({page}) => {
      // A change opens on its title. It may already be open, so only open it
      // when its review is not showing yet.
      const title = accessChanges(page).getByText(CHANGE).first();
      await title.waitFor();
      const approve = accessChanges(page).getByRole('button', {name: 'Approve'});
      if (!(await approve.isVisible())) await title.click();
    },
    ready: ({page}) => accessChanges(page).getByRole('button', {name: 'Approve'}),
    callouts: [
      {label: 'Drafted by an AI', target: ({page}) => accessChanges(page).getByText(CHANGE).first()},
      {label: 'Approve', target: ({page}) => accessChanges(page).getByRole('button', {name: 'Approve'})},
      {label: 'Reject', target: ({page}) => accessChanges(page).getByRole('button', {name: 'Reject'})},
    ],
  },
  {
    id: 'access-check',
    persona: 'owner',
    alt: 'Access control on Check access: pick a person and a record to see whether they can open it, and why.',
    route: accessTab('check'),
    ready: ({page}) => page.getByText('Can this person open this record?'),
    callouts: [
      {label: 'Who', target: ({page}) => page.getByLabel('Check person')},
      {label: 'Which record', target: ({page}) => page.getByPlaceholder('Find a record by name')},
    ],
  },
  {
    id: 'view-as',
    persona: 'owner',
    alt: 'Access control on View as, with Rosa Diaz saved as a persona and View as to open the project read only with exactly her access.',
    route: accessTab('view-as'),
    ready: ({page}) => page.getByRole('button', {name: /^(View as|Open the app as them)$/}).first(),
    callouts: [
      {label: 'View as', target: ({page}) => page.getByRole('button', {name: /^(View as|Open the app as them)$/}).first()},
    ],
  },
];
