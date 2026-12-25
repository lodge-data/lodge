import { Histories, ResolutionApi, Response1FromJSON, TimeseriesSnapshotItem } from '../src';

type RejectedResponse = Awaited<ReturnType<ResolutionApi['rejectResolutionDecision']>>;

function ordinaryResult(result: RejectedResponse): void {
    if (result.type === 'committed_action') {
        const withheld: true = result.resultsWithheld;
        const action: 'accept' | 'reject' | 'specialize' = result.action;
        void [withheld, action];
        // @ts-expect-error Receipt actions retain the declared literal enum.
        result.action = 'unknown';
        // @ts-expect-error A committed receipt has no copied prediction fields.
        result.predictionMetadata;
        return;
    }
    const id: string | null = result.candidateEntityId;
    const score: number | null | undefined = result.score;
    const evidence: Record<string, unknown> | null | undefined = result.evidence;
    const metadata: Record<string, unknown> = result.predictionMetadata;
    const decided: Date | null | undefined = result.decidedAt;
    const tag: 'review_result' = result.type;
    void [id, score, evidence, metadata, decided, tag];
    // @ts-expect-error UUID fields cannot accept a number or arbitrary object.
    result.candidateEntityId = 42;
    // @ts-expect-error Scores remain numeric, including when nullable.
    result.score = { value: 0.8 };
    // @ts-expect-error Evidence is an object, never a scalar.
    result.evidence = 'private';
    // @ts-expect-error Metadata is an object, never a scalar.
    result.predictionMetadata = 42;
    // @ts-expect-error Nullable date fields still have the generated Date representation.
    result.decidedAt = '2026-01-01T00:00:00.000Z';
    // @ts-expect-error Normal results have an exact declared discriminator literal.
    result.type = 'unknown';
}

ordinaryResult(Response1FromJSON({}));

const history: Histories = { source: [{ nested: { complete: 'value' } }] };
const noHistory: Histories = null;
void [history, noHistory];
// @ts-expect-error The declared free object alias is never a scalar.
const wrongHistory: Histories = 42;
// @ts-expect-error The declared free object alias is never a function.
const callableHistory: Histories = () => 42;
// @ts-expect-error A JSON object alias is not an array.
const arrayHistory: Histories = [];

const rawCompact: TimeseriesSnapshotItem['summaries'] = [[{ dimension: 'complete' }, 3, [], {}, null]];
const rawStructured: TimeseriesSnapshotItem['summaries'] = [{ group: {}, observation_count: 3, timestamps: [] }];
const noSummaries: TimeseriesSnapshotItem['summaries'] = null;
void [rawCompact, rawStructured, noSummaries];
for (const item of rawStructured ?? []) {
    if (Array.isArray(item)) {
        const value: unknown = item[0];
        void value;
    } else if (item !== null && typeof item === 'object' && 'observation_count' in item) {
        const count: unknown = item.observation_count;
        void count;
    }
    // @ts-expect-error Opaque raw elements require shape narrowing, not assumed model decoding.
    item.observationCount;
}
// @ts-expect-error Raw summary containers cannot be scalar strings.
const scalarSummaries: TimeseriesSnapshotItem['summaries'] = 'not an array';
