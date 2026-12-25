// Lesson 1, What Lodge is. A first look around the Supply operations project.

import {projectRoute, studioRoute} from '../lib/routes.mjs';

export default [
  {
    id: 'project-library',
    persona: 'owner',
    alt: 'The Supply operations project open on its Library, with the project navigation on the left and the four tutorial tables and the Logistics Control app in the file list.',
    route: projectRoute('workspace'),
    ready: ({page}) => page.getByText('Logistics Control').first(),
    callouts: [
      {label: 'Project navigation', target: ({page}) => page.getByRole('navigation').filter({hasText: 'Data Map'}).first()},
      {label: 'Search Library', target: ({page}) => page.getByPlaceholder('Search in Library')},
    ],
  },
  {
    id: 'data-map-overview',
    persona: 'owner',
    alt: 'The Data Map overview for Supply operations: the pipeline from tables to records, the record kinds, and anything that needs attention.',
    route: studioRoute('section=overview'),
    ready: ({page}) => page.getByRole('region', {name: 'Pipeline'}),
    callouts: [
      {label: 'Pipeline', target: ({page}) => page.getByRole('region', {name: 'Pipeline'})},
      {label: 'Needs attention', target: ({page}) => page.getByRole('region', {name: 'Needs attention'})},
    ],
  },
];
