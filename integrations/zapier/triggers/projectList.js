'use strict';

const { BASE_URL } = require('../lib/http');
const { PROJECT_ID } = require('../lib/samples');

// The projects this connection reaches: every project the person can open,
// or the one project they approved the connection for.
const perform = async (z) => {
  const response = await z.request({ url: `${BASE_URL}/api/auth/me/projects` });
  return response.data.map((project) => ({ id: project.id, name: project.name }));
};

module.exports = {
  key: 'projectList',
  noun: 'Project',
  display: {
    label: 'List Projects',
    description: 'Lists the Lodge projects this connection can reach.',
    hidden: true,
  },
  operation: {
    perform,
    sample: { id: PROJECT_ID, name: 'Distribution Operations' },
    outputFields: [
      { key: 'id', label: 'Project Id' },
      { key: 'name', label: 'Project Name' },
    ],
  },
};
