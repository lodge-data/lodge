const assert = require('node:assert/strict');
const { test } = require('node:test');
const fixture = require('../../../../scripts/tests/fixtures/sdk-timeseries-summaries.json');
const alias = require('../dist/models/Summaries.js');
const snapshot = require('../dist/models/TimeseriesSnapshotItem.js');
const clean = value => JSON.parse(JSON.stringify(value));
const structured = { ...fixture.TimeseriesSummary, values: null, window: null,
  opaque_evidence: { complete: ['all values', null], captured_at: '2026-10-25T12:00:00.000Z' } };

for (const [name, summaries] of Object.entries({
  structured: [fixture.TimeseriesSummary], structured_null_fields: [structured],
  compact: [fixture.compact_summary], mixed: [structured, fixture.compact_summary], nullable: null,
})) {
  test(`composed summary ${name} preserves complete raw wire values`, () => {
    assert.ok(alias.instanceOfSummaries(summaries));
    assert.deepEqual(clean(alias.SummariesToJSON(alias.SummariesFromJSON(summaries))), summaries);
    const wire = { entity_id: '123e4567-e89b-42d3-a456-426614174000', values: [], summaries,
      histories: { flow: [[1, 2], [3, 4]], nullable: null },
      extra_audit: { complete: 'value', nested: [1, null, 3] } };
    const encoded = clean(snapshot.TimeseriesSnapshotItemToJSON(snapshot.TimeseriesSnapshotItemFromJSON(wire)));
    assert.equal(encoded.entity_id, wire.entity_id);
    assert.deepEqual(encoded.histories, wire.histories);
    assert.deepEqual(encoded.extra_audit, wire.extra_audit);
    if (summaries !== null) assert.deepEqual(encoded.summaries, summaries);
  });
}

for (const value of [42, 'opaque', {}, new Date('2026-10-25T12:00:00.000Z')]) {
  test(`composed summary rejects root ${Object.prototype.toString.call(value)}`, () => {
    assert.equal(alias.instanceOfSummaries(value), false);
  });
}
