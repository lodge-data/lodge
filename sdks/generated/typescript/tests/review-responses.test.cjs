const assert = require('node:assert/strict');
const { test } = require('node:test');
const path = require('node:path');
const wire = require('../../../../scripts/tests/fixtures/resolution-review-wire.json');
const proof = process.env.LODGE_SDK_REVIEW_TS_PROOF;
const variants = proof
  ? ['accept', 'reject', 'specialize'].map(action => [action, `${action[0].toUpperCase()}${action.slice(1)}ResolutionDecision200Response`])
  : [['accept', 'Response'], ['reject', 'Response1']];

if (!proof) {
  test('canonical free-object nullable history keeps complete values and refuses scalars', () => {
    const model = require('../dist/models/Histories.js');
    for (const value of [{ source: [{ nested: { complete: 'value', retained: null } }] }, null]) {
      assert.ok(model.instanceOfHistories(value));
      assert.deepEqual(model.HistoriesToJSON(model.HistoriesFromJSON(value)), value);
    }
    for (const value of [42, 'private', [], () => 42, new Date('2026-01-01T00:00:00.000Z')]) {
      assert.equal(model.instanceOfHistories(value), false);
    }
  });
}

for (const [action, model] of variants) {
  const client = require(path.join(proof || path.resolve(__dirname, '../dist'), 'models', model));
  const decode = client[`${model}FromJSON`];
  const encode = client[`${model}ToJSON`];
  const valid = client[`instanceOf${model}`];
  for (const payload of [wire[action], { ...wire.receipt, action }]) {
    test(`${action} complete ${payload.type} roundtrip and decoded guard`, () => {
      const decoded = decode(payload);
      assert.ok(valid(decoded));
      assert.deepEqual(JSON.parse(JSON.stringify(encode(decoded))), payload);
      if (payload.type === 'committed_action') {
        assert.equal(decoded.resultsWithheld, true);
        assert.equal(decoded.decisionId, payload.decision_id);
      } else {
        // Existing consumers retain their original normal-result fields.
        assert.equal((decoded.decision || decoded).pairKey, wire.reject.pair_key);
      }
    });
  }
  if (action === 'reject') {
    test('nullable scalar, date and object fields retain their actual decoded types', () => {
      const payload = { ...wire.reject,
        candidate_entity_id: '00000000-0000-4000-8000-000000000002',
        score: 0.87, evidence: { observations: ['complete source value'] },
        decided_at: '2026-01-01T00:00:00.000Z' };
      const decoded = decode(payload);
      assert.equal(decoded.candidateEntityId, payload.candidate_entity_id);
      assert.equal(decoded.score, payload.score);
      assert.deepEqual(decoded.evidence, payload.evidence);
      assert.ok(decoded.decidedAt instanceof Date);
      assert.ok(valid(decoded));
      assert.deepEqual(JSON.parse(JSON.stringify(encode(decoded))), payload);
    });
    test('explicit nullable normal fields survive the component converters', () => {
      const payload = { ...wire.reject, candidate_id: null, evidence: null, score: null,
        candidate_entity_id: null, predicted_confidence: null };
      assert.deepEqual(JSON.parse(JSON.stringify(encode(decode(payload)))), payload);
    });
  }
  test(`${action} rejects unknown/missing/malformed/ambiguous wire alternatives`, () => {
    const invalid = [
      { ...wire.receipt, type: undefined },
      { ...wire.receipt, type: 'unknown' },
      { ...wire.receipt, type: 'CommittedResolutionReview' },
      { ...wire.receipt, results_withheld: false },
      { ...wire.receipt, results_withheld: 1 },
      { ...wire.receipt, results_withheld: 'true' },
      { ...wire.receipt, decision_id: 42 },
      { ...wire.receipt, action: 'unknown' },
      { ...wire.receipt, ...wire[action], type: 'committed_action' },
      { ...wire[action], [action === 'reject' ? 'id' : 'decision']: undefined },
      { ...wire[action], [action === 'reject' ? 'candidate_entity_id' : 'decision']: 42 },
      ...(action === 'reject' ? [
        { ...wire.reject, predicted_confidence: 'bad' },
        { ...wire.reject, decided_at: 'invalid' },
      ] : []),
    ];
    for (const payload of invalid) assert.throws(() => decode(payload), TypeError);
    assert.equal(valid({ type: 'committed_action', resultsWithheld: false }), false);
    assert.throws(() => encode({ type: 'unknown' }), TypeError);
  });
}
