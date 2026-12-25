import * as Y from "yjs";
import { randomUUID } from "node:crypto";
import { ServerBlockNoteEditor } from "@blocknote/server-util";
import {
  normalizeSpreadsheetYDocWorkbook,
  seedSpreadsheetWorkbook,
  spreadsheetWorkbookFromYDoc,
  spreadsheetYDocHasWorkbook,
} from "./spreadsheetYjs.js";

const MATERIALIZED_TEXT_KEYS = new Set(["body", "source_code"]);
const MATERIALIZED_JSON_KEYS = new Set(["workbook"]);
const BLOCKNOTE_FRAGMENT = "document-store";
const BLOCKNOTE_SCHEMA_VERSION = 1;

const blockNoteEditor = ServerBlockNoteEditor.create();

// Hocuspocus sends a thrown error's ``reason`` to the client in place of its
// generic "permission-denied". A 503 from the API means the deployment cannot
// admit collaboration at all (for example, limits it has no service token to
// meter), which is not the user's access and must not read as if it were.
export const SERVICE_UNAVAILABLE_REASON = "service-unavailable";

async function authenticateConnection(client, token) {
  try {
    return await client.authenticate(token);
  } catch (error) {
    if (error?.status === 503) {
      console.error(
        "[onAuthenticate] Lodge refused collaboration:",
        error.message,
      );
      error.reason = SERVICE_UNAVAILABLE_REASON;
    }
    throw error;
  }
}

export function createHocuspocusHooks({ client }) {
  return {
    async onAuthenticate({
      token,
      documentName,
      instance,
      request,
      socketId,
      connectionConfig = {},
    }) {
      if (!token) {
        throw new Error("Missing realtime token");
      }
      const auth = await authenticateConnection(client, token);
      if (auth.hocuspocus_name !== documentName) {
        throw new Error("Realtime token document mismatch");
      }
      connectionConfig.readOnly = auth.mode !== "write";
      const context = { ...auth, token, resourceConnectionId: randomUUID() };
      if (context.resource_metering) {
        await client.meterResource({
          action: "connect",
          connection_id: context.resourceConnectionId,
          tenant_id: context.tenant_id,
          token,
        });
        try {
          // Hocuspocus shares document-loading promises across handshakes and
          // does not emit onDisconnect when that load fails. Await the same
          // load here so each admitted handshake settles its own reservation.
          await instance.createDocument(
            documentName,
            request,
            socketId,
            connectionConfig,
            context,
          );
        } catch (error) {
          try {
            await releaseResource(client, context);
          } catch (settlementError) {
            console.error(
              "Failed collaboration load needs resource reconciliation",
              context.resourceConnectionId,
              settlementError,
            );
          }
          throw error;
        }
      }
      return context;
    },

    async beforeHandleMessage({ context }) {
      if (context.resource_metering) {
        await client.meterResource({
          action: "message",
          connection_id: context.resourceConnectionId,
          tenant_id: context.tenant_id,
        });
      }
    },

    async connected({ context, socketId, documentName }) {
      await recordRealtimeAuditEvent(client, context, {
        verb: "realtime.connection.join",
        socketId,
        documentName,
      });
    },

    async onLoadDocument({ document, context }) {
      assertContext(context);
      const stored = await client.loadDocument(
        context.collab_document_id,
        context.token,
      );
      if (stored.hocuspocus_name !== context.hocuspocus_name) {
        throw new Error("Stored document scope mismatch");
      }
      if (stored.ydoc_state) {
        Y.applyUpdate(document, Buffer.from(stored.ydoc_state, "hex"));
        if (isDocumentWorkspaceBody(context.hocuspocus_name)) {
          await seedMissingBlockNoteDocument(document, stored);
        } else if (isSpreadsheetWorkbook(context.hocuspocus_name)) {
          seedMissingSpreadsheetWorkbook(document, stored);
        } else {
          seedMissingMaterializedText(
            document,
            context.hocuspocus_name,
            stored,
          );
        }
      } else {
        if (isDocumentWorkspaceBody(context.hocuspocus_name)) {
          await seedMissingBlockNoteDocument(document, stored);
        } else {
          const textKey = getMaterializedTextKey(context.hocuspocus_name);
          if (stored.materialized_text && textKey) {
            document.getText(textKey).insert(0, stored.materialized_text);
          }
          const jsonKey = getMaterializedJsonKey(context.hocuspocus_name);
          if (stored.materialized_json && jsonKey) {
            seedMaterializedJson(document, jsonKey, stored.materialized_json);
          }
        }
      }
    },

    async onStoreDocument({ document, context, lastContext }) {
      const storeContext = context ?? lastContext;
      assertContext(storeContext);
      try {
        const state = Y.encodeStateAsUpdate(document);
        const body = {
          token: storeContext.token,
          ydoc_state_hex: Buffer.from(state).toString("hex"),
        };
        if (isDocumentWorkspaceBody(storeContext.hocuspocus_name)) {
          const materialized = await materializeBlockNoteDocument(document);
          body.materialized_text = materialized.text;
          body.materialized_json = materialized.json;
        } else {
          const textKey = getMaterializedTextKey(storeContext.hocuspocus_name);
          if (textKey) {
            body.materialized_text = document.getText(textKey).toString();
          }
          const jsonKey = getMaterializedJsonKey(storeContext.hocuspocus_name);
          if (jsonKey) {
            body.materialized_json = serializeMaterializedJson(
              document,
              jsonKey,
            );
          }
        }
        await client.storeDocument(storeContext.collab_document_id, body);
      } catch (error) {
        await recordRealtimeAuditEvent(client, storeContext, {
          verb: "realtime.document.store_failed",
          documentName: storeContext.hocuspocus_name,
          errorMessage:
            error instanceof Error ? error.message : "Unknown store failure",
        });
        throw error;
      }
    },

    async onDisconnect({ context, socketId, clientsCount, documentName }) {
      try {
        await releaseResource(client, context);
      } catch (settlementError) {
        // Hocuspocus runs this hook from an unawaited close callback: a
        // rejection here would exit the server and drop every collaborator.
        console.error(
          "Failed collaboration disconnect needs resource reconciliation",
          context?.resourceConnectionId,
          settlementError,
        );
      } finally {
        await recordRealtimeAuditEvent(client, context, {
          verb: "realtime.connection.disconnect",
          socketId,
          clientsCount,
          documentName,
        });
      }
    },
  };
}

async function releaseResource(client, context) {
  if (context?.resource_metering) {
    await client.meterResource({
      action: "disconnect",
      connection_id: context.resourceConnectionId,
      tenant_id: context.tenant_id,
    });
  }
}

async function recordRealtimeAuditEvent(
  client,
  context,
  { verb, socketId, clientsCount, documentName, errorMessage },
) {
  if (!context?.token || !context?.collab_document_id) {
    return;
  }
  try {
    await client.auditDocumentEvent(context.collab_document_id, {
      token: context.token,
      verb,
      socket_id: socketId ?? null,
      clients_count: clientsCount ?? null,
      error_message: errorMessage ? String(errorMessage).slice(0, 512) : null,
    });
  } catch (error) {
    console.warn("failed to record realtime audit event", {
      verb,
      documentName,
      error: error instanceof Error ? error.message : String(error),
    });
  }
}

function assertContext(context) {
  if (
    !context?.token ||
    !context?.collab_document_id ||
    !context?.hocuspocus_name
  ) {
    throw new Error("Realtime document context missing");
  }
}

function getDocKey(hocuspocusName) {
  return String(hocuspocusName).split(":").at(-1);
}

function getAssetKind(hocuspocusName) {
  return String(hocuspocusName).split(":").at(1);
}

function isDocumentWorkspaceBody(hocuspocusName) {
  return (
    getAssetKind(hocuspocusName) === "document_workspace" &&
    getDocKey(hocuspocusName) === "body"
  );
}

function isSpreadsheetWorkbook(hocuspocusName) {
  return (
    getAssetKind(hocuspocusName) === "spreadsheet_workspace" &&
    getDocKey(hocuspocusName) === "workbook"
  );
}

function getMaterializedTextKey(hocuspocusName) {
  const docKey = getDocKey(hocuspocusName);
  return MATERIALIZED_TEXT_KEYS.has(docKey) ? docKey : null;
}

function getMaterializedJsonKey(hocuspocusName) {
  const docKey = getDocKey(hocuspocusName);
  return MATERIALIZED_JSON_KEYS.has(docKey) ? docKey : null;
}

async function materializeBlockNoteDocument(document) {
  if (
    document.getXmlFragment(BLOCKNOTE_FRAGMENT).length === 0 &&
    document.getText("body").length > 0
  ) {
    await seedMissingBlockNoteDocument(document, {
      materialized_text: document.getText("body").toString(),
      materialized_json: {},
    });
  }
  const blocks = blockNoteEditor.yDocToBlocks(document, BLOCKNOTE_FRAGMENT);
  return {
    text: await blockNoteEditor.blocksToMarkdownLossy(blocks),
    json: {
      format: "blocknote",
      schema_version: BLOCKNOTE_SCHEMA_VERSION,
      blocks,
    },
  };
}

async function seedMissingBlockNoteDocument(document, stored) {
  const fragment = document.getXmlFragment(BLOCKNOTE_FRAGMENT);
  if (fragment.length > 0) {
    return;
  }

  const blocks = await blocksFromStoredMaterialization(
    stored,
    document.getText("body").toString(),
  );
  if (blocks.length === 0) {
    return;
  }

  let imported;
  try {
    imported = blockNoteEditor.blocksToYDoc(blocks, BLOCKNOTE_FRAGMENT);
  } catch (err) {
    const fallback = stored.materialized_text || "";
    if (!fallback.trim()) {
      throw err;
    }
    imported = blockNoteEditor.blocksToYDoc(
      await blockNoteEditor.tryParseMarkdownToBlocks(fallback),
      BLOCKNOTE_FRAGMENT,
    );
  }
  try {
    Y.applyUpdate(document, Y.encodeStateAsUpdate(imported));
  } finally {
    imported.destroy();
  }
}

async function blocksFromStoredMaterialization(stored, legacyYText = "") {
  if (legacyYText.trim()) {
    return blockNoteEditor.tryParseMarkdownToBlocks(legacyYText);
  }

  const maybeBlocks = stored.materialized_json?.blocks;
  if (
    stored.materialized_json?.format === "blocknote" &&
    Array.isArray(maybeBlocks)
  ) {
    return maybeBlocks;
  }

  const legacyBody = stored.materialized_text || "";
  if (!legacyBody.trim()) {
    return [];
  }
  return blockNoteEditor.tryParseMarkdownToBlocks(legacyBody);
}

function serializeMaterializedJson(document, docKey) {
  if (docKey === "workbook") {
    return spreadsheetWorkbookFromYDoc(document);
  }
  return {};
}

function seedMaterializedJson(document, docKey, materializedJson) {
  if (docKey === "workbook") {
    seedSpreadsheetWorkbook(document, materializedJson);
  }
}

function seedMissingSpreadsheetWorkbook(document, stored) {
  if (spreadsheetYDocHasWorkbook(document)) {
    normalizeSpreadsheetYDocWorkbook(document);
    return;
  }
  seedSpreadsheetWorkbook(document, stored.materialized_json);
}

function seedMissingMaterializedText(document, hocuspocusName, stored) {
  const textKey = getMaterializedTextKey(hocuspocusName);
  if (!textKey || !stored.materialized_text) {
    return;
  }
  const text = document.getText(textKey);
  if (text.length === 0) {
    text.insert(0, stored.materialized_text);
  }
}
