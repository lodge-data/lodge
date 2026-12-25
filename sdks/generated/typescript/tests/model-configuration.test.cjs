const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  ModelAssetUpdateFromJSON,
  ModelAssetUpdateToJSON,
} = require('../dist/models/ModelAssetUpdate.js');

for (const version of [undefined, 7]) {
  test(`model configuration keeps ${version === undefined ? 'legacy' : 'conditional'} updates`, () => {
    const payload = { description: "Owner's current description" };
    if (version !== undefined) payload.expected_config_version = version;
    const parsed = ModelAssetUpdateFromJSON(payload);
    assert.equal(parsed.expectedConfigVersion, version);
    const encoded = JSON.parse(JSON.stringify(ModelAssetUpdateToJSON(parsed)));
    assert.deepEqual(encoded, payload);
  });
}
