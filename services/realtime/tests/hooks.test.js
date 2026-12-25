import assert from "node:assert/strict";
import test from "node:test";

import { ServerBlockNoteEditor } from "@blocknote/server-util";
import * as Y from "yjs";

import {
  createHocuspocusHooks,
  SERVICE_UNAVAILABLE_REASON,
} from "../src/hooks.js";
import { seedSpreadsheetWorkbook } from "../src/spreadsheetYjs.js";

const blockNoteEditor = ServerBlockNoteEditor.create();

async function blockNoteMarkdown(document) {
  return (
    await blockNoteEditor.blocksToMarkdownLossy(
      blockNoteEditor.yDocToBlocks(document, "document-store"),
    )
  ).trim();
}

test("authenticate returns token-bearing context for matching document", async () => {
  const hooks = createHocuspocusHooks({
    client: {
      authenticate: async (token) => ({
        token,
        hocuspocus_name: "project:document_workspace:asset:body",
        collab_document_id: "collab-id",
        mode: "write",
      }),
    },
  });

  const context = await hooks.onAuthenticate({
    token: "session-token",
    documentName: "project:document_workspace:asset:body",
  });

  assert.equal(context.token, "session-token");
  assert.equal(context.collab_document_id, "collab-id");
});

test("authenticate rejects tokens scoped to another document", async () => {
  const hooks = createHocuspocusHooks({
    client: {
      authenticate: async () => ({
        hocuspocus_name: "project:document_workspace:asset:other",
      }),
    },
  });

  await assert.rejects(
    hooks.onAuthenticate({
      token: "session-token",
      documentName: "project:document_workspace:asset:body",
    }),
    /document mismatch/,
  );
});

test("a deployment that cannot admit collaboration is not reported as an access denial", async () => {
  const unavailable = Object.assign(new Error("no realtime service token"), {
    status: 503,
  });
  const hooks = createHocuspocusHooks({
    client: {
      authenticate: async () => {
        throw unavailable;
      },
    },
  });

  await assert.rejects(
    hooks.onAuthenticate({ token: "session-token", documentName: "doc" }),
    (error) => error.reason === SERVICE_UNAVAILABLE_REASON,
  );
});

test("an access refusal keeps Hocuspocus's own permission-denied reason", async () => {
  const forbidden = Object.assign(new Error("Realtime token expired"), {
    status: 403,
  });
  const hooks = createHocuspocusHooks({
    client: {
      authenticate: async () => {
        throw forbidden;
      },
    },
  });

  await assert.rejects(
    hooks.onAuthenticate({ token: "session-token", documentName: "doc" }),
    (error) => error.reason === undefined && /expired/.test(error.message),
  );
});

test("load applies stored ydoc state", async () => {
  const source = new Y.Doc();
  source.getText("body").insert(0, "hello");
  const encoded = Buffer.from(Y.encodeStateAsUpdate(source)).toString("hex");
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:document_workspace:asset:body",
        ydoc_state: encoded,
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(target.getText("body").toString(), "hello");
  assert.equal(await blockNoteMarkdown(target), "hello");
});

test("load seeds body text from materialized text when no ydoc exists", async () => {
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:document_workspace:asset:body",
        ydoc_state: null,
        materialized_text: "seed text",
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(await blockNoteMarkdown(target), "seed text");
});

test("load recovers body text when stored ydoc is empty but materialized text exists", async () => {
  const empty = new Y.Doc();
  const encoded = Buffer.from(Y.encodeStateAsUpdate(empty)).toString("hex");
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:document_workspace:asset:body",
        ydoc_state: encoded,
        materialized_text: "persisted draft",
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(await blockNoteMarkdown(target), "persisted draft");
});

test("load falls back to materialized text when stored BlockNote json is invalid", async () => {
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:document_workspace:asset:body",
        ydoc_state: null,
        materialized_text: "valid fallback",
        materialized_json: {
          format: "blocknote",
          blocks: [{ type: "not-a-block" }],
        },
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(await blockNoteMarkdown(target), "valid fallback");
});

test("load preserves nonempty ydoc text over materialized text", async () => {
  const source = new Y.Doc();
  source.getText("body").insert(0, "live ydoc text");
  const encoded = Buffer.from(Y.encodeStateAsUpdate(source)).toString("hex");
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:document_workspace:asset:body",
        ydoc_state: encoded,
        materialized_text: "older materialized text",
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(target.getText("body").toString(), "live ydoc text");
  assert.equal(await blockNoteMarkdown(target), "live ydoc text");
});

test("load seeds transform source code from materialized text when no ydoc exists", async () => {
  const target = new Y.Doc();
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:transform:asset:source_code",
        ydoc_state: null,
        materialized_text: "SELECT 1",
      }),
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:transform:asset:source_code",
    },
  });

  assert.equal(target.getText("source_code").toString(), "SELECT 1");
});

test("store posts encoded ydoc state with the scoped token", async () => {
  const document = new Y.Doc();
  document.getText("body").insert(0, "saved");
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      storeDocument: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onStoreDocument({
    document,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
  });

  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "collab-id");
  assert.equal(calls[0][1].token, "session-token");
  assert.equal(calls[0][1].materialized_text.trim(), "saved");
  assert.equal(calls[0][1].materialized_json.format, "blocknote");
  assert.equal(calls[0][1].materialized_json.schema_version, 1);
  assert.equal(calls[0][1].materialized_json.blocks[0].type, "paragraph");
  assert.match(calls[0][1].ydoc_state_hex, /^[0-9a-f]+$/);
});

test("connected records a realtime join audit event", async () => {
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      auditDocumentEvent: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.connected({
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
    socketId: "socket-1",
    documentName: "project:document_workspace:asset:body",
  });

  assert.deepEqual(calls, [
    [
      "collab-id",
      {
        token: "session-token",
        verb: "realtime.connection.join",
        socket_id: "socket-1",
        clients_count: null,
        error_message: null,
      },
    ],
  ]);
});

test("disconnect records a realtime disconnect audit event", async () => {
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      auditDocumentEvent: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onDisconnect({
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:document_workspace:asset:body",
    },
    socketId: "socket-1",
    clientsCount: 2,
    documentName: "project:document_workspace:asset:body",
  });

  assert.equal(calls[0][0], "collab-id");
  assert.equal(calls[0][1].verb, "realtime.connection.disconnect");
  assert.equal(calls[0][1].clients_count, 2);
});

test("store failures record a realtime write-failure audit event", async () => {
  const document = new Y.Doc();
  document.getText("source_code").insert(0, "SELECT 1");
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      storeDocument: async () => {
        throw new Error("database unavailable");
      },
      auditDocumentEvent: async (...args) => {
        calls.push(args);
      },
    },
  });

  await assert.rejects(
    hooks.onStoreDocument({
      document,
      context: {
        token: "session-token",
        collab_document_id: "collab-id",
        hocuspocus_name: "project:transform:asset:source_code",
      },
    }),
    /database unavailable/,
  );

  assert.equal(calls[0][0], "collab-id");
  assert.equal(calls[0][1].verb, "realtime.document.store_failed");
  assert.equal(calls[0][1].error_message, "database unavailable");
});

test("store posts transform source code as materialized text", async () => {
  const document = new Y.Doc();
  document.getText("source_code").insert(0, "SELECT 2");
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      storeDocument: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onStoreDocument({
    document,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:transform:asset:source_code",
    },
  });

  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "collab-id");
  assert.equal(calls[0][1].token, "session-token");
  assert.equal(calls[0][1].materialized_text, "SELECT 2");
  assert.match(calls[0][1].ydoc_state_hex, /^[0-9a-f]+$/);
});

test("load seeds spreadsheet workbook maps from materialized json", async () => {
  const workbook = {
    id: "workbook-1",
    sheetOrder: ["sheet1"],
    sheets: {
      sheet1: {
        id: "sheet1",
        name: "Sheet1",
        rowCount: 2,
        columnCount: 2,
        cellData: {
          0: { 0: { v: "name" } },
          1: { 0: { v: "Ada" }, 1: { v: 42 } },
        },
      },
    },
  };
  const target = new Y.Doc();
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
        ydoc_state: null,
        materialized_json: workbook,
      }),
      storeDocument: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
    },
  });
  await hooks.onStoreDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
    },
  });

  assert.equal(calls.length, 1);
  assert.equal(
    calls[0][1].materialized_json.sheets.sheet1.cellData["1"]["0"].v,
    "Ada",
  );
  assert.equal(
    calls[0][1].materialized_json.sheets.sheet1.cellData["1"]["1"].v,
    42,
  );
});

test("load preserves stored spreadsheet ydoc over older materialized json", async () => {
  const live = new Y.Doc();
  seedSpreadsheetWorkbook(live, {
    id: "workbook-1",
    sheetOrder: ["sheet1"],
    sheets: {
      sheet1: {
        id: "sheet1",
        name: "Sheet1",
        rowCount: 1,
        columnCount: 1,
        cellData: { 0: { 0: { v: "live" } } },
      },
    },
  });
  const encoded = Buffer.from(Y.encodeStateAsUpdate(live)).toString("hex");
  const target = new Y.Doc();
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      loadDocument: async () => ({
        hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
        ydoc_state: encoded,
        materialized_json: {
          sheetOrder: ["sheet1"],
          sheets: {
            sheet1: {
              id: "sheet1",
              name: "Sheet1",
              cellData: { 0: { 0: { v: "stale" } } },
            },
          },
        },
      }),
      storeDocument: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onLoadDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
    },
  });
  await hooks.onStoreDocument({
    document: target,
    context: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:spreadsheet_workspace:asset:workbook",
    },
  });

  assert.equal(
    calls[0][1].materialized_json.sheets.sheet1.cellData["0"]["0"].v,
    "live",
  );
});

test("store accepts hocuspocus lastContext payloads", async () => {
  const document = new Y.Doc();
  document.getText("source_code").insert(0, "SELECT 3");
  const calls = [];
  const hooks = createHocuspocusHooks({
    client: {
      storeDocument: async (...args) => {
        calls.push(args);
      },
    },
  });

  await hooks.onStoreDocument({
    document,
    lastContext: {
      token: "session-token",
      collab_document_id: "collab-id",
      hocuspocus_name: "project:transform:asset:source_code",
    },
  });

  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "collab-id");
  assert.equal(calls[0][1].token, "session-token");
  assert.equal(calls[0][1].materialized_text, "SELECT 3");
});
