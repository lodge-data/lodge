import { Server } from "@hocuspocus/server";

import { readConfig } from "./config.js";
import { LodgeRealtimeClient } from "./lodgeClient.js";
import { createHocuspocusHooks } from "./hooks.js";

const config = readConfig();
const client = new LodgeRealtimeClient({
  apiBaseUrl: config.apiBaseUrl,
  serviceToken: config.serviceToken,
});
const hooks = createHocuspocusHooks({ client });

const server = new Server({
  name: "lodge-realtime",
  port: config.port,
  address: config.address,
  quiet: config.quiet,
  debounce: 1000,
  maxDebounce: 5000,
  timeout: 30000,
  ...hooks,
});

server.listen();

process.on("SIGTERM", async () => {
  await server.destroy();
  process.exit(0);
});

process.on("SIGINT", async () => {
  await server.destroy();
  process.exit(0);
});
