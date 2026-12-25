// Routes the shots open, built from the world that seed_world.py and
// stage_scenes.py wrote. Each takes the world and returns a path.

export const projectRoute = (suffix) => ({world}) => `/projects/${world.projectId}/${suffix}`;

// The Data Map (the project's ontology workspace), with the agent panel closed.
export const studioRoute = (query) => ({world}) =>
  `/projects/${world.projectId}/research?workspace_kind=ontology&workspace_id=${world.projectId}&agent=closed&${query}`;

function lookup(world, collection, label, name) {
  const id = world[collection]?.[name];
  if (!id) throw new Error(`The world has no ${label} named ${name}`);
  return id;
}

export const recordRoute = (name) => ({world}) =>
  `/projects/${world.projectId}/entities/${lookup(world, 'entityIds', 'record', name)}`;

export const tableRoute = (name) => ({world}) =>
  `/projects/${world.projectId}/tables/${lookup(world, 'tableIds', 'table', name)}`;
