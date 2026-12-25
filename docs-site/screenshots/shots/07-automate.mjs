// Lesson 7, Automate. stage_scenes.py made the "Expedite by air freight"
// action that needs approval, Theo's proposed run waiting for it, a disarmed
// automation, and the "Morning exception digest" pipeline.

import {projectRoute, studioRoute} from '../lib/routes.mjs';

export default [
  {
    id: 'pipeline-canvas',
    persona: 'owner',
    alt: 'The Morning exception digest pipeline: a step that finds open delivery exceptions feeding a step that sends the digest in Lodge.',
    route: ({world}) => `/projects/${world.projectId}/research?workspace_kind=workflow_automation&workspace_id=${world.pipelineId}&agent=closed`,
    ready: ({page}) => page.getByTestId('managed-pipeline-canvas').getByText('Send the digest in Lodge').first(),
    callouts: [
      {label: 'Find records', target: ({page}) => page.getByTestId('managed-pipeline-canvas').getByText('Find open delivery exceptions').first()},
      {label: 'Notify', target: ({page}) => page.getByTestId('managed-pipeline-canvas').getByText('Send the digest in Lodge').first()},
      {label: 'Add step', target: ({page}) => page.getByRole('button', {name: 'Add step'})},
    ],
  },
  {
    id: 'actions-list',
    persona: 'owner',
    alt: 'The Data Map Actions list: each action names the kind it acts on and the state change it makes, including Expedite by air freight.',
    route: studioRoute('section=actions'),
    ready: ({page}) => page.getByText('Expedite by air freight').first(),
    callouts: [
      {label: 'New: needs approval', target: ({page}) => page.getByText('Expedite by air freight').first()},
      {label: 'Its state change', target: ({page}) => page.getByText('Moves Needs review to Investigating').first()},
      {label: 'The app\'s reroute', target: ({page}) => page.getByText('Reroute via El Paso').first()},
    ],
  },
  {
    id: 'automations-list',
    persona: 'owner',
    alt: 'The Data Map Automations list with Expedite exceptions stuck for a day, which is off until someone arms it.',
    route: studioRoute('section=automations'),
    ready: ({page}) => page.getByText('Expedite exceptions stuck for a day').first(),
    callouts: [
      {label: 'Off until armed', target: ({page}) => page.getByRole('button', {name: 'Arm'}).first()},
    ],
  },
  {
    id: 'approvals-queue',
    persona: 'owner',
    alt: 'The Approvals page with Theo\'s proposal to expedite EXC-1064 by air freight, waiting for Approve & run or Reject.',
    route: projectRoute('approvals'),
    ready: ({page}) => page.getByRole('button', {name: 'Approve & run'}).first(),
    callouts: [
      {label: 'Approve & run', target: ({page}) => page.getByRole('button', {name: 'Approve & run'}).first()},
      {label: 'Reject', target: ({page}) => page.getByRole('button', {name: 'Reject'}).first()},
    ],
  },
];
