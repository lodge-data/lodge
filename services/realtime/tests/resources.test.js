import assert from "node:assert/strict";
import test from "node:test";
import { Hocuspocus } from "@hocuspocus/server";

import { createHocuspocusHooks } from "../src/hooks.js";

test("authenticated token mode controls the server's write permission", async () => {
  for (const mode of ["read", "write", undefined]) {
    const hooks = createHocuspocusHooks({
      client: {
        authenticate: async () => ({ hocuspocus_name: "doc", mode }),
      },
    });
    const connectionConfig = { readOnly: false };
    await hooks.onAuthenticate({
      token: "signed",
      documentName: "doc",
      connectionConfig,
    });
    assert.equal(connectionConfig.readOnly, mode !== "write");
  }
});

test("resource admission precedes collaboration and refused messages are not accepted", async () => {
  const calls = [];
  const client = {
    authenticate: async () => ({
      resource_metering: true,
      tenant_id: "tenant",
      hocuspocus_name: "doc",
    }),
    meterResource: async (body) => {
      calls.push(body);
      if (body.action === "message")
        throw new Error("Collaboration allowance exhausted");
    },
  };
  const hooks = createHocuspocusHooks({ client });
  const context = await hooks.onAuthenticate({
    token: "signed",
    documentName: "doc",
    instance: {
      createDocument: async () => {
        assert.equal(calls[0].action, "connect");
      },
    },
  });
  assert.equal(calls[0].action, "connect");
  await assert.rejects(
    hooks.beforeHandleMessage({ context }),
    /allowance exhausted/,
  );
  await hooks.onDisconnect({ context });
  assert.deepEqual(
    calls.map((call) => call.action),
    ["connect", "message", "disconnect"],
  );
  assert.equal(calls[2].token, undefined);
  assert.equal(calls[2].connection_id, calls[0].connection_id);
});

test("shared failed document loads settle every admitted handshake", async () => {
  const calls = [];
  const loadError = new Error("Document storage is unavailable");
  let loads = 0;
  const client = {
    authenticate: async () => ({
      resource_metering: true,
      tenant_id: "tenant",
      collab_document_id: "collab",
      hocuspocus_name: "doc",
    }),
    meterResource: async (body) => {
      calls.push(body);
    },
    loadDocument: async () => {
      loads += 1;
      await new Promise((resolve) => setImmediate(resolve));
      throw loadError;
    },
  };
  const hooks = createHocuspocusHooks({ client });
  const documents = [];
  const instance = new Hocuspocus({
    quiet: true,
    ...hooks,
    onLoadDocument: async (payload) => {
      documents.push(payload.document);
      await hooks.onLoadDocument(payload);
    },
  });
  const request = new Request("http://localhost/collaboration");
  try {
    const results = await Promise.allSettled(
      ["first", "second"].map((socketId) =>
        hooks.onAuthenticate({
          token: "signed",
          documentName: "doc",
          instance,
          request,
          socketId,
          connectionConfig: { isAuthenticated: false, readOnly: false },
        }),
      ),
    );
    assert.equal(loads, 1);
    assert.ok(
      results.every(
        (result) => result.status === "rejected" && result.reason === loadError,
      ),
    );
    const connected = calls.filter((call) => call.action === "connect");
    const released = calls.filter((call) => call.action === "disconnect");
    assert.equal(connected.length, 2);
    assert.deepEqual(
      new Set(released.map((call) => call.connection_id)),
      new Set(connected.map((call) => call.connection_id)),
    );
    assert.equal(instance.loadingDocuments.size, 0);
  } finally {
    for (const document of documents)
      if (!document.isDestroyed) document.destroy();
    for (const document of instance.documents.values())
      await instance.unloadDocument(document);
  }
});

test("a failed disconnect settlement is logged instead of exiting the server", async () => {
  const audited = [];
  const settlementError = new Error("Internal Server Error");
  const client = {
    meterResource: async () => {
      throw settlementError;
    },
    auditDocumentEvent: async (_id, body) => {
      audited.push(body.verb);
    },
  };
  const hooks = createHocuspocusHooks({ client });
  const logged = [];
  const originalError = console.error;
  console.error = (...args) => logged.push(args);
  try {
    await hooks.onDisconnect({
      context: {
        resource_metering: true,
        resourceConnectionId: "connection",
        tenant_id: "tenant",
        token: "signed",
        collab_document_id: "collab",
      },
    });
  } finally {
    console.error = originalError;
  }
  assert.deepEqual(audited, ["realtime.connection.disconnect"]);
  assert.equal(logged.length, 1);
  assert.equal(logged[0][1], "connection");
  assert.equal(logged[0][2], settlementError);
});
