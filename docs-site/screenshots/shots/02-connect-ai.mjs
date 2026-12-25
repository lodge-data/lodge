// Lesson 2, Connect your AI. stage_scenes.py saved the project goal, issued
// the Setup key, registered the Claude client, and had the AI post one card.

import {createHash, randomBytes} from 'node:crypto';

import {projectRoute} from '../lib/routes.mjs';

const setupRoute = projectRoute('setup');

async function pickYourAi(page, choice) {
  await page.getByRole('button', {name: /Pick your AI/}).click();
  await page.getByRole('radio', {name: choice}).click();
}

// The consent page an AI client opens when it signs in. The PKCE challenge is
// a fresh random value, as a real client sends. The shot stops before Approve.
function consentRoute({world}) {
  const verifier = randomBytes(32).toString('base64url');
  const query = new URLSearchParams({
    client_id: world.oauthClient.clientId,
    redirect_uri: world.oauthClient.redirectUri,
    response_type: 'code',
    code_challenge: createHash('sha256').update(verifier).digest('base64url'),
    code_challenge_method: 'S256',
    state: randomBytes(8).toString('hex'),
  });
  return `/oauth/authorize?${query}`;
}

const card = page => page.getByRole('region', {name: 'Which delivery exceptions should I watch first?'});

export default [
  {
    id: 'setup-pick-your-ai',
    persona: 'owner',
    alt: 'Setup, Pick your AI, with Claude.ai, ChatGPT or Gemini selected and the Lodge server address to paste into the assistant.',
    route: setupRoute,
    steps: ({page}) => pickYourAi(page, 'Claude.ai, ChatGPT or Gemini'),
    ready: ({page}) => page.getByText('Lodge server address'),
    scrollTo: ({page}) => page.getByText('Lodge server address'),
    callouts: [
      {label: 'Pick your AI', target: ({page}) => page.getByRole('radiogroup', {name: 'Pick your AI'})},
      {label: 'Lodge server address', target: ({page}) => page.getByText('Lodge server address')},
    ],
  },
  {
    id: 'setup-coding-agent',
    persona: 'owner',
    alt: 'Setup, Pick your AI, with A coding agent such as Claude Code selected and the Create key and instructions button.',
    route: setupRoute,
    steps: ({page}) => pickYourAi(page, 'A coding agent such as Claude Code'),
    ready: ({page}) => page.getByRole('button', {name: 'Create key and instructions'}),
    scrollTo: ({page}) => page.getByRole('button', {name: 'Create key and instructions'}),
    callouts: [
      {label: 'Create key and instructions', target: ({page}) => page.getByRole('button', {name: 'Create key and instructions'})},
    ],
  },
  {
    id: 'oauth-consent',
    persona: 'owner',
    alt: 'The Allow Claude to use Lodge? consent page, with the Permissions checklist and Advanced opened to Limit this connection to one project.',
    route: consentRoute,
    steps: async ({page}) => {
      await page.getByText('Advanced').click();
      await page.getByRole('checkbox', {name: 'Limit this connection to one project'}).check();
      await page.getByRole('combobox', {name: 'Project'}).selectOption({label: 'Supply operations'});
    },
    ready: ({page}) => page.getByRole('heading', {name: 'Allow Claude to use Lodge?'}),
    callouts: [
      {label: 'Permissions', target: ({page}) => page.getByText('Permissions', {exact: true})},
      {label: 'One project only', target: ({page}) => page.getByRole('checkbox', {name: 'Limit this connection to one project'})},
      {label: 'Approve', target: ({page}) => page.getByRole('button', {name: 'Approve'})},
    ],
  },
  {
    id: 'decision-card',
    persona: 'owner',
    alt: 'Waiting on you on the Setup page, with a decision card the AI posted asking which delivery exceptions to watch first.',
    route: ({world}) => `/projects/${world.projectId}/setup?request=${world.inputRequestId}`,
    ready: ({page}) => card(page),
    callouts: [
      {label: 'Asked by your AI', target: ({page}) => card(page).getByText(/^Asked by /)},
      {label: 'Send answer', target: ({page}) => card(page).getByRole('button', {name: 'Send answer'})},
    ],
  },
  {
    id: 'api-keys',
    persona: 'owner',
    alt: 'Admin, API Keys, listing the Setup agent key limited to the Supply operations project.',
    route: () => '/admin/api-keys',
    ready: ({page}) => page.getByText('Setup agent: Supply operations').first(),
    callouts: [
      {label: 'The AI\'s key', target: ({page}) => page.getByRole('row').filter({hasText: 'Setup agent: Supply operations'})},
    ],
  },
];
