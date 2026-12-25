/**
 * Lodge TypeScript SDK -- public entry point.
 *
 * A small core (`createClient`, `ApiError`) plus four project-scoped
 * namespaces: `ontology`, `operations`, `assets` and `network`. Those four
 * are the same modules App Workspace runs, bound to HTTP here and to the host
 * bridge there, so app code moves between the two unchanged.
 *
 * `createLodgeClient` is for your own app's frontend: it reads through an app
 * registered in Lodge, as the user your identity provider signed in.
 */

export {
  createClient,
  type LodgeClient,
  type ClientOptions,
} from "./client.js";
export type { AppWorkspaceSource } from "./app_workspace_source.js";
export {
  createLodgeClient,
  publicAppPath,
  type GetToken,
  type GetTokenContext,
  type LodgeAppClient,
  type LodgeAppClientOptions,
} from "./app_client.js";
export {
  holdsKey,
  parseViewer,
  tileVisible,
  type Viewer,
  type ViewerDependent,
  type ViewerGuest,
  type ViewerKey,
  type ViewerLinkedRecord,
  type ViewerUser,
} from "./viewer.js";
export { ApiError } from "./errors.js";
export {
  FileUploadError,
  type FileUploadOptions,
  type FileUploadSession,
} from "./file_uploads.js";
export {
  DEFAULT_ETAG_CACHE_SIZE,
  DEFAULT_RETRY_POLICY,
  type RetryPolicy,
} from "./http_resilience.js";
export { markReady } from "./ready.js";
export {
  derivedAverage,
  derivedCompleteness,
  derivedCount,
  derivedSum,
  derivedValue,
  listenForValueMenus,
  lodgeDerivedRef,
  lodgeRef,
  lodgeRelationshipRef,
  openValueMenu,
  parseAggregateHow,
  parseValueRef,
  relationshipValueRef,
  valueRef,
  valueRefsFromElement,
  type AggregateHow,
  type AggregateOp,
  type DerivedOptions,
  type DerivedValue,
  type ValueMenuRequest,
  type ValueRef,
  type ValueRefAttributes,
} from "./value_refs.js";
export {
  isRetryableSummaryError,
  summaryRetryAfterMs,
  type SummaryRetryPolicy,
} from "./summary_retry.js";
export {
  createOntologyReads,
  OntologyRequestError,
  type DocumentCitation,
  type EntityDocumentCitations,
  type EntityPage,
  type EntityRecord,
  type EntityRef,
  type IdentifierMatch,
  type IdentifierResolution,
  type IdentifierResolutionItem,
  type EntityRelationshipPage,
  type EntityRelationshipsBatch,
  type EntitySnapshotBatch,
  type ListEntitiesOptions,
  type OntologyCatalog,
  type OntologyReads,
  type OntologyTransport,
  type Page,
  type RelationshipRecord,
  type RelationshipTraversal,
  type ResolvedEntities,
  type ResolveIdentifiersOptions,
  type SnapshotValue,
  type SummaryProjectionIndex,
  type SummaryProjectionMeasure,
  type SummaryTransitionBin,
  type SummaryTransitionCount,
  type SummaryTransitionMembershipCount,
  type SummaryTransitionPair,
  type SummaryTransitionRow,
  type SummaryTransitions,
  type SummaryTransitionsRequest,
  type TimeSeriesSummary,
  type TraversedRelationship,
  type TraverseRelationshipsOptions,
} from "./ontology.js";

export {
  createOperations,
  OperationRequestError,
  type Operations,
} from "./operations.js";
export type {
  ApplyOperationOptions,
  ApproveOperationRunOptions,
  CreateEntityInput,
  ListOperationRunsOptions,
  ListOperationTypesOptions,
  NotAppliedValue,
  OperationApprovalPresenter,
  OperationEventRecord,
  OperationRunRecord,
  OperationTypeRecord,
  ReplacedHandEdit,
  SourceWritebackOutcome,
} from "./operation_types.js";
export { notAppliedOf, sourceWritebackOf } from "./operation_types.js";
export {
  EntityEvidenceRequestError,
  type AssertPropertyFromDocumentInput,
  type RecordedDocumentCitation,
  type PropertyEvidenceRecorded,
} from "./entity_evidence.js";
export {
  createAccess,
  AccessRequestError,
  type Access,
  type AccessChange,
  type AccessChangeDraft,
  type AccessChangePreview,
  type AccessOperation,
  type AccessValidation,
  type AccessWarning,
  type PersonPreview,
  type SpotCheckLine,
  type WhoSeesWhatJob,
  type WhoSeesWhatRequest,
} from "./access.js";
export {
  createAssetReads,
  AssetRequestError,
  sniffImageContentType,
  type AssetReads,
  MAX_QUOTE_CHARS,
  type BinaryAsset,
  type CitationDirection,
  type DocumentPage,
  type DocumentPageElement,
  type DocumentUploadResult,
  type FileRecord,
  type MediaUrl,
  type VideoStoryboard,
  type VideoRecord,
  type QuoteVerification,
  type QuoteVerificationStatus,
  type VerifyQuoteInput,
  type CitationsOptions,
  type LineageDirection,
  type LineageOptions,
  type PreviewTableOptions,
  type SearchAssetsOptions,
} from "./assets.js";
export {
  createNetworkReads,
  NetworkRequestError,
  type GraphBounds,
  type GraphSpace,
  type NetworkGraphOptions,
  type OntologyGraphOptions,
  type DependencyOptions,
  type DependencyRule,
  type DependencyResult,
  type NetworkGraphResult,
  type NetworkReads,
} from "./network.js";
export type {
  ComputedValue,
  ComputedValueChangedInput,
  ComputedValueRerun,
  EntityComputedValues,
  GetEntityComputedValuesOptions,
} from "./ontology_computed_values.js";
export type {
  BinaryResponse,
  BinaryTransport,
  LodgeTransport,
  ReadTransport,
  RequestOptions,
  UploadTransport,
  WriteTransport,
} from "./transport.js";
export {
  createAppSdk,
  configureAppSdk,
  capabilities,
  describe,
  call,
  refreshData,
  publishContext,
  fetchUrl,
  listEntityTypes,
  getOntologyCatalog,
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
  getAssetLineage,
  getAssetCitations,
  getAssetUpstreamEvidence,
  searchAssets,
  previewTable,
  getLiveSourceRow,
  uploadFile,
  getUploadLimits,
  getFileUpload,
  listFileUploads,
  cancelFileUpload,
  uploadDocument,
  getDocumentPage,
  verifyDocumentQuote,
  getEntityAvatar,
  getFileUrl,
  getFileContent,
  listVideos,
  getVideo,
  getMediaUrl,
  getVideoStoryboard,
  getVideoStoryboardSheet,
  getNetworkGraph,
  getOntologyGraph,
  getOntologyDependencies,
  getEntityBrief,
  listEntityScores,
  getViewer,
  sources,
  ontologyOf,
  networkOf,
  setGuardianConsent,
  type ConfigureAppSdkOptions,
  type EntityBriefOptions,
  type EntityScoresOptions,
  type ExternalFetchResponse,
  type PortableAppSdk,
} from "./app.js";

// There is deliberately no `Generated` namespace. Per-operation bindings were
// once meant to come from `openapi-python-client`/`openapi-typescript` output
// committed under ./generated/, but that output was never committed, so the
// re-export dangled and the package did not compile. The hand-written modules
// above cover the surface with better types and the same code running in the
// App Workspace sandbox, so the generator story is gone rather than stubbed.

export {
  createPipelineRuns,
  type PipelineRuns,
  type PipelineRun,
  type PipelineTrigger,
} from "./pipelines.js";
export {
  listPipelineTriggers,
  startPipelineRun,
  getPipelineRun,
  listPipelineRuns,
  cancelPipelineRun,
  promoteFile,
} from "./app.js";
