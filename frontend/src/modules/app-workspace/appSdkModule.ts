import ontologySource from "../../../../sdks/typescript/src/ontology.ts?raw";
import ontologyComputedValuesSource from "../../../../sdks/typescript/src/ontology_computed_values.ts?raw";
import ontologySummarySource from "../../../../sdks/typescript/src/ontology_summary.ts?raw";
import summaryRetrySource from "../../../../sdks/typescript/src/summary_retry.ts?raw";
import ontologyEntityReadsSource from "../../../../sdks/typescript/src/ontology_entity_reads.ts?raw";
import ontologyTimeSeriesReadsSource from "../../../../sdks/typescript/src/ontology_timeseries_reads.ts?raw";
import ontologyTransitionsSource from "../../../../sdks/typescript/src/ontology_transitions.ts?raw";
import operationsSource from "../../../../sdks/typescript/src/operations.ts?raw";
import entityEvidenceSource from "../../../../sdks/typescript/src/entity_evidence.ts?raw";
import assetsSource from "../../../../sdks/typescript/src/assets.ts?raw";
import assetValidationSource from "../../../../sdks/typescript/src/asset_validation.ts?raw";
import videoReadsSource from "../../../../sdks/typescript/src/video_reads.ts?raw";
import pipelinesSource from "../../../../sdks/typescript/src/pipelines.ts?raw";
import fileUploadsSource from "../../../../sdks/typescript/src/file_uploads.ts?raw";
import networkSource from "../../../../sdks/typescript/src/network.ts?raw";
import valueRefsSource from "../../../../sdks/typescript/src/value_refs.ts?raw";
import recordPicturesSource from "./appRecordPictures.ts?raw";
import viewerSource from "../../../../sdks/typescript/src/viewer.ts?raw";

/**
 * The published SDK's own modules, served to the sandbox bundler as virtual
 * modules under the same specifiers the npm package uses.
 *
 * They are separate modules rather than one concatenated blob because each
 * declares its own private helpers (`invalid`, `options`, `integer`); pasted
 * into a single scope those would collide. Keeping module boundaries also
 * means the specifier an app imports here is the specifier it imports after
 * it moves out of Lodge.
 */
export const APP_SDK_SHARED_MODULES: Readonly<Record<string, string>> = {
  "@lodge/sdk/ontology": ontologySource,
  "@lodge/sdk/ontology-computed-values": ontologyComputedValuesSource,
  "@lodge/sdk/ontology-summary": ontologySummarySource,
  "@lodge/sdk/summary-retry": summaryRetrySource,
  "@lodge/sdk/ontology-entity-reads": ontologyEntityReadsSource,
  "@lodge/sdk/ontology-timeseries-reads": ontologyTimeSeriesReadsSource,
  "@lodge/sdk/ontology-transitions": ontologyTransitionsSource,
  "@lodge/sdk/operations": operationsSource,
  "@lodge/sdk/entity-evidence": entityEvidenceSource,
  "@lodge/sdk/assets": assetsSource,
  "@lodge/sdk/asset-validation": assetValidationSource,
  "@lodge/sdk/video-reads": videoReadsSource,
  "@lodge/sdk/pipelines": pipelinesSource,
  "@lodge/sdk/file-uploads": fileUploadsSource,
  "@lodge/sdk/network": networkSource,
  "@lodge/sdk/value-refs": valueRefsSource,
  "@lodge/sdk/viewer": viewerSource,
  "@lodge/sdk/record-pictures": recordPicturesSource,
};

/**
 * `@lodge/sdk` inside App Workspace: the published package's modules bound to
 * the host bridge instead of to HTTP.
 *
 * Every signature here matches `createClient(...)`'s namespaces exactly, so
 * an app moves out of the workspace by replacing these named imports with
 * that client and changing nothing else. The transport is the only
 * difference: here the host enforces the route allowlist and substitutes the
 * workspace's project for the `current` sentinel, so app code never holds a
 * project id or a credential.
 */
export const APP_SDK_MODULE_SOURCE = String.raw`
import { createOntologyReads, CURRENT_PROJECT } from "@lodge/sdk/ontology";
import { createOperations } from "@lodge/sdk/operations";
import { createAssetReads } from "@lodge/sdk/assets";
import { createPipelineRuns } from "@lodge/sdk/pipelines";
import { createNetworkReads } from "@lodge/sdk/network";
import * as valueRefs from "@lodge/sdk/value-refs";
import { showRecordPictures } from "@lodge/sdk/record-pictures";
export { holdsKey, tileVisible } from "@lodge/sdk/viewer";

const rpc = (method, args) => globalThis.__lodgeRpc(method, args);

// This is the same discover/describe/call contract available in the Lodge
// agent shell. The server exposes only capabilities explicitly approved for
// App Workspace and fixes project scope and caller identity outside app code.
// Externally these functions call the same governed HTTP endpoint directly.
export const capabilities = () => rpc("capabilities", {});
export const describe = (name) => rpc("describe", { name });
export const call = (name, args = {}) =>
  rpc("call", { name, arguments: args });

// The transport every shared module is built on. JSON travels over the "api"
// RPC, bytes over "apiBinary", and uploads over "apiUpload"; all are
// route-checked by the host.
const transport = {
  // The preview host gives up on a request after 30 seconds.
  timesOut: true,
  get: (path, query) => rpc("api", { method: "GET", path, query }),
  // options.approval === "app" tells the host this app presents the approval
  // for any run the request creates, so the host dialog stays closed.
  post: (path, query, body, options) =>
    rpc("api", {
      method: "POST",
      path,
      query,
      body,
      ...(options?.approval === "app" ? { approval: "app" } : {}),
      ...(options?.folderId ? { folderId: options.folderId } : {}),
      ...(options?.idempotencyKey
        ? { idempotencyKey: options.idempotencyKey }
        : {}),
    }),
  patch: (path, query, body) =>
    rpc("api", { method: "PATCH", path, query, body }),
  delete: (path, query) => rpc("api", { method: "DELETE", path, query }),
  uploadPart: (path, file, sha256) => rpc("apiUpload", { path, file, sha256 }),
  getBinary: (path, query) => rpc("apiBinary", { path, query }),
  // The file itself crosses the bridge; the host posts it to this project.
  upload: (path, file, filename, fields) =>
    rpc("apiUpload", { path, file, filename, ...(fields ? { fields } : {}) }),
};

const ontology = createOntologyReads(transport, CURRENT_PROJECT);
export const {
  listEntityTypes,
  listEntities,
  countEntities,
  getEntities,
  resolveEntities,
  resolveIdentifiers,
  searchEntities,
  listRelationships,
  listEntityRelationships,
  getEntitiesRelationships,
  traverseRelationships,
  listOperationalObjects,
  getEntity,
  getEntityFacets,
  getEntityDocumentCitations,
  listPropertyValues,
  listEntityTimeSeries,
  getEntityTimeSeries,
  getEntityTimeSeriesSnapshot,
  getEntitiesTimeSeriesSnapshot,
  queryEntitiesTimeSeriesSummary,
  getEntityLifecycle,
  getEntityComputedValues,
} = ontology;

// Reads of a source project this app was approved for: the same modules as
// client.ontology(projectId) and client.network(projectId) of the published
// package. A published app names a project from sources(); the host forwards
// it and the server answers 404 for any project the app does not read. The
// workspace preview reads the same sources (those the previewing person can
// read too) and refuses any other project, and any write to a source.
export const ontologyOf = (projectId) => createOntologyReads(transport, projectId);
export const networkOf = (projectId) => createNetworkReads(transport, projectId);

const operations = createOperations(transport, CURRENT_PROJECT);
export const {
  listOperationTypes,
  getEntityOperations,
  applyOperation,
  applyOperationById,
  updateOperationRunParameters,
  updateOperationRunTargetProperties,
  listOperationRuns,
  approveOperationRun,
  rejectOperationRun,
  requestOperationRunRevision,
  getOperationRunEvents,
  createEntity,
  assertPropertyFromDocument,
} = operations;

const pipelines = createPipelineRuns(transport, CURRENT_PROJECT);
export const { listPipelineTriggers, startPipelineRun, getPipelineRun, listPipelineRuns, cancelPipelineRun } = pipelines;

const assets = createAssetReads(transport, CURRENT_PROJECT);
export const {
  getAssetLineage,
  getAssetCitations,
  getAssetUpstreamEvidence,
  searchAssets,
  getLiveSourceRow,
  previewTable,
  uploadFile,
  promoteFile,
  getUploadLimits,
  getFileUpload,
  listFileUploads,
  cancelFileUpload,
  uploadDocument,
  getDocumentPage,
  verifyDocumentQuote,
  listVideos,
  getVideo,
  getFileContent,
  getVideoStoryboard,
  getVideoStoryboardSheet,
} = assets;

// Playback URLs are paths on the Lodge origin; a media element in the sandbox
// needs them absolute, because the app document itself is a blob module.
export const getMediaUrl = async (fileId) => {
  const minted = await assets.getMediaUrl(fileId);
  return { ...minted, url: new URL(minted.url, globalThis.location.href).href };
};

// The byte reads are handed to app code as object URLs rather than buffers.
// The URL is minted inside the sandbox from the app's own realm, so its
// lifetime belongs to the app in both environments; revoke it when done.
export const getEntityAvatar = async (entityId) => {
  const avatar = await assets.getEntityAvatar(entityId);
  if (!avatar) return null;
  return URL.createObjectURL(
    new Blob([avatar.buffer], { type: avatar.contentType }),
  );
};
// A record's avatar_url works as an <img src> in here too.
showRecordPictures(getEntityAvatar);
export const getFileUrl = async (
  fileId,
  contentType = "application/octet-stream",
) => {
  const file = await assets.getFileContent(fileId);
  return URL.createObjectURL(
    new Blob([file.buffer], { type: file.contentType || contentType }),
  );
};

// Resolves to { status: "ready", buffer, projectionStatus,
// currentSignature, etag } or { status: "preparing", detail }.
// The ready buffer is transferred rather than JSON-encoded.
const network = createNetworkReads(transport, CURRENT_PROJECT);
export const { getNetworkGraph, getOntologyGraph, getOntologyDependencies } = network;

// Insights. The brief is what one entity touches, what is active around it,
// the latest things naming it, and a score made of named parts; the scores
// list is every briefed entity's recorded score this week, biggest move
// first. Both are reads; see docs/api/entity-brief.md.
export const getEntityBrief = (entityId, options = {}) =>
  transport.get(
    "/network/entity/" + encodeURIComponent(String(entityId)) + "/brief",
    {
      project_id: CURRENT_PROJECT,
      ...(options.scoreProperty ? { score_property: options.scoreProperty } : {}),
      ...(options.signalDays ? { signal_days: options.signalDays } : {}),
    },
  );
export const listEntityScores = (options = {}) =>
  transport.get("/network/entity-scores", {
    project_id: CURRENT_PROJECT,
    ...(options.entityType ? { entity_type: options.entityType } : {}),
    ...(options.limit ? { limit: options.limit } : {}),
  });

// Marks a screen as ready for use. The host records the time from the app
// starting to this call under the screen label, for operators. A fixed label
// only (no ids or names). Does nothing outside the workspace host; the
// published SDK's markReady behaves the same way.
export const markReady = (screen) => {
  const hook = globalThis.__lodgeMarkReady;
  if (typeof hook === "function") hook(screen);
};

// Tags naming the Lodge data a value came from. A right-click on a tagged
// element, or openValueMenu from a map or chart pick, asks the host to show
// the value's source row, lineage and why it has that value; a derived value
// (derivedSum, derivedCount, ...) opens as a breakdown of its inputs, said
// the way the app computed it ({ where: "status is open" }). Untagged
// elements keep the browser menu. The frame only forwards references; the
// host validates them and reads provenance as the person viewing the app.
export const {
  derivedAverage,
  derivedCompleteness,
  derivedCount,
  derivedSum,
  derivedValue,
  lodgeDerivedRef,
  lodgeRef,
  lodgeRelationshipRef,
  openValueMenu,
  relationshipValueRef,
  valueRef,
} = valueRefs;
// One-way over the host bridge: the host validates the references and
// answers null once the menu is open. A refusal is an app bug, so it lands
// in the console the preview diagnostics read.
globalThis.__lodgeValueMenu = (request) => {
  rpc("valueMenu", request).catch((error) => console.error(error));
  return true;
};
if (typeof globalThis.document !== "undefined") {
  valueRefs.listenForValueMenus(globalThis.document, globalThis.__lodgeValueMenu);
}

// Who is using the app. A published app resolves the signed-in person as
// { signedIn: true, subject, claims, guest, keys, linkedRecord, linkedRecords,
// tiles, dependents }: the claims the publication allows from their verified
// sign-in, the data keys they hold, the records that represent them (every
// one they may read, as { entityId, entityType, name }), whether each tile
// declared in lodge.app.json is theirs, and the minors a guardian may consent
// for. Everywhere else it resolves { signedIn: false, tiles, linkedRecords };
// the workspace preview adds preview: true, so the author sees every tile, and
// fills linkedRecords for the Lodge user previewing (the viewed person under
// view-as), so "my athletes" can follow those records. The app never sees the
// token itself. holdsKey(viewer, "department:quality") and
// tileVisible(viewer, "team-view") answer from that result.
export const getViewer = () => rpc("viewer", {});

// The ids of the other projects this published app was approved to read (the
// owners of each project approve it), for ontologyOf(id) and networkOf(id).
// In the workspace preview, the approved sources the previewing person reads.
export const sources = async () => (await getViewer()).sourceProjectIds ?? [];

// A signed-in guardian consents for (true) or withdraws consent for (false) a
// minor they are a guardian of. Only a published app has guardians.
export const setGuardianConsent = (minorGuestId, consent) =>
  rpc("guardianConsent", { minorGuestId, consent });

// Ends the guest's session in an app that signs guests in with a Lodge link, so
// the next person at a shared screen must ask for a link of their own.
export const signOut = () => rpc("signOut", {});

// Host-only surfaces. These have no external counterpart because they act on
// the workspace shell itself, not on project data.
export const getOutbox = (before) => rpc("getOutbox", { before });
export const updateOutbox = (body) => rpc("updateOutbox", { body });
export const searchAddresses = (query) => rpc("searchAddresses", { query });
export const refreshData = () => rpc("refreshData", {});
export const publishContext = (context) => rpc("publishContext", context);

// The browser's own fetch() cannot leave this frame: the preview is served
// with connect-src 'none'. This routes through Lodge instead, where the
// project's allowed-hosts setting decides whether the request happens at all.
// Resolves to { status, url, headers, body, truncated }; body is text, so
// parse it yourself. Rejects with the reason when a host is not allowed.
// An app that moves out of the workspace has no CSP jail and should call
// fetch() directly, which is the one call that does not port verbatim.
export const fetchUrl = (url, options = {}) =>
  rpc("fetch", { ...options, url });
`;
