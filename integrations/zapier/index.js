'use strict';

const authentication = require('./authentication');
const createRecord = require('./creates/createRecord');
const updateRecord = require('./creates/updateRecord');
const { handleErrors, includeBearerToken } = require('./lib/http');
const findRecord = require('./searches/findRecord');
const { entityTypeList, writableEntityTypeList } = require('./triggers/entityTypeList');
const newRecord = require('./triggers/newRecord');
const projectList = require('./triggers/projectList');
const recordList = require('./triggers/recordList');
const updatedRecord = require('./triggers/updatedRecord');

const byKey = (...definitions) =>
  Object.fromEntries(definitions.map((definition) => [definition.key, definition]));

module.exports = {
  version: require('./package.json').version,
  platformVersion: require('zapier-platform-core').version,
  flags: { cleanInputData: false },
  authentication,
  beforeRequest: [includeBearerToken],
  afterResponse: [handleErrors],
  triggers: byKey(
    newRecord,
    updatedRecord,
    projectList,
    entityTypeList,
    writableEntityTypeList,
    recordList,
  ),
  creates: byKey(createRecord, updateRecord),
  searches: byKey(findRecord),
  searchOrCreates: {
    findRecord: {
      key: 'findRecord',
      display: {
        label: 'Find or Create Record',
        description: 'Finds a record by name or property value, and creates it when none matches.',
      },
      search: 'findRecord',
      create: 'createRecord',
    },
  },
};
