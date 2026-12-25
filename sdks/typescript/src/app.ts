/**
 * The portable App Workspace surface.
 *
 * Workspace source imports named functions from `@lodge/sdk`. External apps
 * keep those imports and call `configureAppSdk` once at startup. The methods
 * below then use the same shared namespace implementations over HTTP instead
 * of the embedded postMessage transport.
 */

import {
  createClient,
  request,
  type ClientOptions,
  type LodgeClient,
} from "./client.js";
import type { OntologyReads } from "./ontology.js";
import type { Operations } from "./operations.js";
import type { PipelineRuns } from "./pipelines.js";
import type { AssetReads } from "./assets.js";
import type { NetworkReads } from "./network.js";
import type { Viewer } from "./viewer.js";

export interface ConfigureAppSdkOptions extends ClientOptions {
  projectId: string;
}

export interface ExternalFetchResponse {
  status: number;
  url: string;
  headers: Record<string, string>;
  body: string;
  truncated: false;
}

export interface EntityBriefOptions {
  scoreProperty?: string;
  signalDays?: number;
}

export interface EntityScoresOptions {
  entityType?: string;
  limit?: number;
}

export type PortableAppSdk = PipelineRuns &
  OntologyReads &
  Operations &
  Pick<
    AssetReads,
    | "getAssetLineage"
    | "getAssetCitations"
    | "getAssetUpstreamEvidence"
    | "searchAssets"
    | "getLiveSourceRow"
    | "previewTable"
    | "uploadFile"
    | "promoteFile"
    | "getUploadLimits"
    | "getFileUpload"
    | "listFileUploads"
    | "cancelFileUpload"
    | "uploadDocument"
    | "getDocumentPage"
    | "verifyDocumentQuote"
    | "listVideos"
    | "getVideo"
    | "getMediaUrl"
    | "getVideoStoryboard"
    | "getVideoStoryboardSheet"
    | "getFileContent"
  > & {
    capabilities(): Promise<unknown>;
    describe(name: string): Promise<unknown>;
    call(name: string, args?: Record<string, unknown>): Promise<unknown>;
    getEntityAvatar(entityId: string): Promise<string | null>;
    getFileUrl(fileId: string, contentType?: string): Promise<string>;
    getNetworkGraph: NetworkReads["getNetworkGraph"];
    getOntologyGraph: NetworkReads["getOntologyGraph"];
    getOntologyDependencies: NetworkReads["getOntologyDependencies"];
    getEntityBrief(
      entityId: string,
      options?: EntityBriefOptions,
    ): Promise<unknown>;
    listEntityScores(options?: EntityScoresOptions): Promise<unknown>;
    refreshData(): Promise<null>;
    publishContext(context: Record<string, unknown>): Promise<null>;
    getViewer(): Promise<Viewer>;
    /**
     * The source projects the app was approved to read; none for an API-key app.
     * In the App Workspace preview, the approved sources of the app's live
     * publication that the previewing person can read too.
     */
    sources(): Promise<string[]>;
    /**
     * Reads of a project from `sources()`, the same module as
     * `client.ontology(projectId)`. Any other project is refused: 404 in a
     * published app, an error in the preview. A source is read only.
     */
    ontologyOf(projectId: string): OntologyReads;
    /** Network reads of a project from `sources()`, as `client.network(projectId)`. */
    networkOf(projectId: string): NetworkReads;
    setGuardianConsent(minorGuestId: string, consent: boolean): Promise<void>;
    fetchUrl(
      url: string,
      options?: RequestInit,
    ): Promise<ExternalFetchResponse>;
  };

function objectUrl(buffer: ArrayBuffer, contentType: string): string {
  if (
    typeof URL.createObjectURL !== "function" ||
    typeof Blob === "undefined"
  ) {
    throw new Error("Object URLs are unavailable in this runtime.");
  }
  return URL.createObjectURL(new Blob([buffer], { type: contentType }));
}

function capabilityCall(
  client: LodgeClient,
  projectId: string,
  body: Record<string, unknown>,
): Promise<unknown> {
  return request(client.ctx, {
    method: "POST",
    path: "/api/app-workspaces/capabilities",
    query: { project_id: projectId },
    body,
  });
}

export function createAppSdk(options: ConfigureAppSdkOptions): PortableAppSdk {
  const { projectId, ...clientOptions } = options;
  if (!projectId) throw new Error("createAppSdk: projectId is required");
  const client = createClient(clientOptions);
  const ontology = client.ontology(projectId);
  const operations = client.operations(projectId);
  const assets = client.assets(projectId);
  const network = client.network(projectId);

  return {
    ...client.pipelines(projectId),
    ...ontology,
    ...operations,
    getAssetLineage: assets.getAssetLineage,
    getAssetCitations: assets.getAssetCitations,
    getAssetUpstreamEvidence: assets.getAssetUpstreamEvidence,
    searchAssets: assets.searchAssets,
    getLiveSourceRow: assets.getLiveSourceRow,
    previewTable: assets.previewTable,
    uploadFile: assets.uploadFile,
    promoteFile: assets.promoteFile,
    getUploadLimits: assets.getUploadLimits,
    getFileUpload: assets.getFileUpload,
    listFileUploads: assets.listFileUploads,
    cancelFileUpload: assets.cancelFileUpload,
    uploadDocument: assets.uploadDocument,
    getDocumentPage: assets.getDocumentPage,
    verifyDocumentQuote: assets.verifyDocumentQuote,
    listVideos: assets.listVideos,
    getVideo: assets.getVideo,
    getFileContent: assets.getFileContent,
    getVideoStoryboard: assets.getVideoStoryboard,
    getVideoStoryboardSheet: assets.getVideoStoryboardSheet,
    // A media element needs the playback URL absolute; the server names it
    // as a path on the Lodge origin this client talks to.
    async getMediaUrl(fileId) {
      const minted = await assets.getMediaUrl(fileId);
      return { ...minted, url: new URL(minted.url, client.ctx.baseUrl).href };
    },
    capabilities: () =>
      capabilityCall(client, projectId, { action: "capabilities" }),
    describe: (name) =>
      capabilityCall(client, projectId, { action: "describe", name }),
    call: (name, args = {}) =>
      capabilityCall(client, projectId, {
        action: "call",
        name,
        arguments: args,
      }),
    async getEntityAvatar(entityId) {
      const avatar = await assets.getEntityAvatar(entityId);
      return avatar ? objectUrl(avatar.buffer, avatar.contentType) : null;
    },
    async getFileUrl(fileId, contentType = "application/octet-stream") {
      const file = await assets.getFileContent(fileId);
      return objectUrl(file.buffer, file.contentType || contentType);
    },
    getNetworkGraph: network.getNetworkGraph,
    getOntologyGraph: network.getOntologyGraph,
    getOntologyDependencies: network.getOntologyDependencies,
    getEntityBrief: (entityId, briefOptions = {}) =>
      request(client.ctx, {
        method: "GET",
        path: `/api/network/entity/${encodeURIComponent(entityId)}/brief`,
        query: {
          project_id: projectId,
          score_property: briefOptions.scoreProperty,
          signal_days: briefOptions.signalDays,
        },
      }),
    listEntityScores: (scoreOptions = {}) =>
      request(client.ctx, {
        method: "GET",
        path: "/api/network/entity-scores",
        query: {
          project_id: projectId,
          entity_type: scoreOptions.entityType,
          limit: scoreOptions.limit,
        },
      }),
    // The external transport has no host read cache or shell context.
    refreshData: async () => null,
    publishContext: async () => null,
    // An app configured with an API key reads as the key, not as one of its
    // users. An app whose users sign in uses createLodgeClient's getViewer.
    getViewer: async () => ({ signedIn: false, linkedRecords: [] }),
    sources: async () => [],
    ontologyOf: (sourceProjectId) => client.ontology(sourceProjectId),
    networkOf: (sourceProjectId) => client.network(sourceProjectId),
    setGuardianConsent: async () => {
      throw new Error(
        "An app configured with an API key has no signed-in guardian. " +
          "Use createLodgeClient with the guardian's token.",
      );
    },
    async fetchUrl(url, init = {}) {
      const response = await client.ctx.fetch(url, init);
      const headers: Record<string, string> = {};
      response.headers.forEach((value, key) => {
        headers[key.toLowerCase()] = value;
      });
      return {
        status: response.status,
        url: response.url,
        headers,
        body: await response.text(),
        truncated: false,
      };
    },
  };
}

let configured: PortableAppSdk | null = null;

/** Configure the named `@lodge/sdk` exports used by lifted workspace source. */
export function configureAppSdk(
  options: ConfigureAppSdkOptions,
): PortableAppSdk {
  configured = createAppSdk(options);
  return configured;
}

function app(): PortableAppSdk {
  if (!configured) {
    throw new Error(
      "@lodge/sdk is not configured. Call configureAppSdk({ baseUrl, projectId, apiKey }) before using workspace imports.",
    );
  }
  return configured;
}

export const capabilities: PortableAppSdk["capabilities"] = (...args) =>
  app().capabilities(...args);
export const describe: PortableAppSdk["describe"] = (...args) =>
  app().describe(...args);
export const call: PortableAppSdk["call"] = (...args) => app().call(...args);
export const refreshData: PortableAppSdk["refreshData"] = (...args) =>
  app().refreshData(...args);
export const publishContext: PortableAppSdk["publishContext"] = (...args) =>
  app().publishContext(...args);
export const getViewer: PortableAppSdk["getViewer"] = (...args) =>
  app().getViewer(...args);
export const sources: PortableAppSdk["sources"] = (...args) => app().sources(...args);
export const ontologyOf: PortableAppSdk["ontologyOf"] = (...args) =>
  app().ontologyOf(...args);
export const networkOf: PortableAppSdk["networkOf"] = (...args) =>
  app().networkOf(...args);
export const setGuardianConsent: PortableAppSdk["setGuardianConsent"] = (
  ...args
) => app().setGuardianConsent(...args);
export const fetchUrl: PortableAppSdk["fetchUrl"] = (...args) =>
  app().fetchUrl(...args);

export const listEntityTypes: OntologyReads["listEntityTypes"] = (...args) =>
  app().listEntityTypes(...args);
export const getOntologyCatalog: OntologyReads["getOntologyCatalog"] = (
  ...args
) => app().getOntologyCatalog(...args);
export const listEntities: OntologyReads["listEntities"] = (...args) =>
  app().listEntities(...args);
export const countEntities: OntologyReads["countEntities"] = (...args) =>
  app().countEntities(...args);
export const getEntities: OntologyReads["getEntities"] = (...args) =>
  app().getEntities(...args);
export const resolveEntities: OntologyReads["resolveEntities"] = (...args) =>
  app().resolveEntities(...args);
export const resolveIdentifiers: OntologyReads["resolveIdentifiers"] = (
  ...args
) => app().resolveIdentifiers(...args);
export const searchEntities: OntologyReads["searchEntities"] = (...args) =>
  app().searchEntities(...args);
export const listRelationships: OntologyReads["listRelationships"] = (
  ...args
) => app().listRelationships(...args);
export const listEntityRelationships: OntologyReads["listEntityRelationships"] =
  (...args) => app().listEntityRelationships(...args);
export const getEntitiesRelationships: OntologyReads["getEntitiesRelationships"] =
  (...args) => app().getEntitiesRelationships(...args);
export const traverseRelationships: OntologyReads["traverseRelationships"] = (
  ...args
) => app().traverseRelationships(...args);
export const listOperationalObjects: OntologyReads["listOperationalObjects"] = (
  ...args
) => app().listOperationalObjects(...args);
export const getEntity: OntologyReads["getEntity"] = (...args) =>
  app().getEntity(...args);
export const getEntityFacets: OntologyReads["getEntityFacets"] = (...args) =>
  app().getEntityFacets(...args);
export const getEntityDocumentCitations: OntologyReads["getEntityDocumentCitations"] =
  (...args) => app().getEntityDocumentCitations(...args);
export const listPropertyValues: OntologyReads["listPropertyValues"] = (
  ...args
) => app().listPropertyValues(...args);
export const listEntityTimeSeries: OntologyReads["listEntityTimeSeries"] = (
  ...args
) => app().listEntityTimeSeries(...args);
export const getEntityTimeSeries: OntologyReads["getEntityTimeSeries"] = (
  ...args
) => app().getEntityTimeSeries(...args);
export const getEntityTimeSeriesSnapshot: OntologyReads["getEntityTimeSeriesSnapshot"] =
  (...args) => app().getEntityTimeSeriesSnapshot(...args);
export const getEntitiesTimeSeriesSnapshot: OntologyReads["getEntitiesTimeSeriesSnapshot"] =
  (...args) => app().getEntitiesTimeSeriesSnapshot(...args);
export const queryEntitiesTimeSeriesSummary: OntologyReads["queryEntitiesTimeSeriesSummary"] =
  (...args) => app().queryEntitiesTimeSeriesSummary(...args);
export const getEntityLifecycle: OntologyReads["getEntityLifecycle"] = (
  ...args
) => app().getEntityLifecycle(...args);
export const getEntityComputedValues: OntologyReads["getEntityComputedValues"] =
  (...args) => app().getEntityComputedValues(...args);

export const listOperationTypes: Operations["listOperationTypes"] = (...args) =>
  app().listOperationTypes(...args);
export const getEntityOperations: Operations["getEntityOperations"] = (
  ...args
) => app().getEntityOperations(...args);
export const applyOperation: Operations["applyOperation"] = (...args) =>
  app().applyOperation(...args);
export const applyOperationById: Operations["applyOperationById"] = (...args) =>
  app().applyOperationById(...args);
export const updateOperationRunParameters: Operations["updateOperationRunParameters"] =
  (...args) => app().updateOperationRunParameters(...args);
export const updateOperationRunTargetProperties: Operations["updateOperationRunTargetProperties"] =
  (...args) => app().updateOperationRunTargetProperties(...args);
export const listOperationRuns: Operations["listOperationRuns"] = (...args) =>
  app().listOperationRuns(...args);
export const approveOperationRun: Operations["approveOperationRun"] = (
  ...args
) => app().approveOperationRun(...args);
export const rejectOperationRun: Operations["rejectOperationRun"] = (...args) =>
  app().rejectOperationRun(...args);
export const requestOperationRunRevision: Operations["requestOperationRunRevision"] =
  (...args) => app().requestOperationRunRevision(...args);
export const createEntity: Operations["createEntity"] = (...args) =>
  app().createEntity(...args);
export const assertPropertyFromDocument: Operations["assertPropertyFromDocument"] =
  (...args) => app().assertPropertyFromDocument(...args);
export const getOperationRunEvents: Operations["getOperationRunEvents"] = (
  ...args
) => app().getOperationRunEvents(...args);

export const getAssetLineage: AssetReads["getAssetLineage"] = (...args) =>
  app().getAssetLineage(...args);
export const getAssetCitations: AssetReads["getAssetCitations"] = (...args) =>
  app().getAssetCitations(...args);
export const getAssetUpstreamEvidence: AssetReads["getAssetUpstreamEvidence"] =
  (...args) => app().getAssetUpstreamEvidence(...args);
export const searchAssets: AssetReads["searchAssets"] = (...args) =>
  app().searchAssets(...args);
export const uploadFile: AssetReads["uploadFile"] = (...args) =>
  app().uploadFile(...args);
export const getUploadLimits: AssetReads["getUploadLimits"] = (...args) =>
  app().getUploadLimits(...args);
export const getFileUpload: AssetReads["getFileUpload"] = (...args) =>
  app().getFileUpload(...args);
export const listFileUploads: AssetReads["listFileUploads"] = (...args) =>
  app().listFileUploads(...args);
export const cancelFileUpload: AssetReads["cancelFileUpload"] = (...args) =>
  app().cancelFileUpload(...args);
export const previewTable: AssetReads["previewTable"] = (...args) =>
  app().previewTable(...args);
export const getLiveSourceRow: AssetReads["getLiveSourceRow"] = (...args) =>
  app().getLiveSourceRow(...args);
export const uploadDocument: AssetReads["uploadDocument"] = (...args) =>
  app().uploadDocument(...args);
export const getDocumentPage: AssetReads["getDocumentPage"] = (...args) =>
  app().getDocumentPage(...args);
export const verifyDocumentQuote: AssetReads["verifyDocumentQuote"] = (
  ...args
) => app().verifyDocumentQuote(...args);
export const listVideos: AssetReads["listVideos"] = (...args) =>
  app().listVideos(...args);
export const getVideo: AssetReads["getVideo"] = (...args) =>
  app().getVideo(...args);
export const getFileContent: AssetReads["getFileContent"] = (...args) =>
  app().getFileContent(...args);
export const getMediaUrl: AssetReads["getMediaUrl"] = (...args) =>
  app().getMediaUrl(...args);
export const getVideoStoryboard: AssetReads["getVideoStoryboard"] = (...args) =>
  app().getVideoStoryboard(...args);
export const getVideoStoryboardSheet: AssetReads["getVideoStoryboardSheet"] = (
  ...args
) => app().getVideoStoryboardSheet(...args);
export const getEntityAvatar: PortableAppSdk["getEntityAvatar"] = (...args) =>
  app().getEntityAvatar(...args);
export const getFileUrl: PortableAppSdk["getFileUrl"] = (...args) =>
  app().getFileUrl(...args);
export const getNetworkGraph: NetworkReads["getNetworkGraph"] = (...args) =>
  app().getNetworkGraph(...args);
export const getEntityBrief: PortableAppSdk["getEntityBrief"] = (...args) =>
  app().getEntityBrief(...args);
export const listEntityScores: PortableAppSdk["listEntityScores"] = (...args) =>
  app().listEntityScores(...args);

export const getOntologyGraph: NetworkReads["getOntologyGraph"] = (...args) =>
  app().getOntologyGraph(...args);

export const getOntologyDependencies: PortableAppSdk["getOntologyDependencies"] =
  (...args) => app().getOntologyDependencies(...args);

export const listPipelineTriggers: PipelineRuns["listPipelineTriggers"] = (
  ...args
) => app().listPipelineTriggers(...args);
export const startPipelineRun: PipelineRuns["startPipelineRun"] = (...args) =>
  app().startPipelineRun(...args);
export const getPipelineRun: PipelineRuns["getPipelineRun"] = (...args) =>
  app().getPipelineRun(...args);
export const listPipelineRuns: PipelineRuns["listPipelineRuns"] = (...args) =>
  app().listPipelineRuns(...args);
export const cancelPipelineRun: PipelineRuns["cancelPipelineRun"] = (...args) =>
  app().cancelPipelineRun(...args);
export const promoteFile: AssetReads["promoteFile"] = (...args) =>
  app().promoteFile(...args);
