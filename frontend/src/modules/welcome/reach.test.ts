import { describe, expect, it } from "vitest";

import { webAICanReach } from "./reach";

describe("webAICanReach", () => {
  it.each([
    "http://127.0.0.1:8000/api/mcp",
    "http://localhost:8080/api/mcp",
    "https://localhost/api/mcp",
    "https://[::1]/api/mcp",
    "https://10.1.2.3/api/mcp",
    "https://172.20.0.4/api/mcp",
    "https://192.168.1.20/api/mcp",
    "https://100.64.0.1/api/mcp",
    "https://lodge/api/mcp",
    "https://lodge.local/api/mcp",
    "https://lodge.corp.internal/api/mcp",
    "http://lodge.example.com/api/mcp",
  ])("cannot reach %s", (address) => expect(webAICanReach(address)).toBe(false));

  it.each([
    "https://lodge.example.com/api/mcp",
    "https://localhost.example.com/api/mcp",
    "https://172.15.0.4/api/mcp",
    "https://100.200.1.2/api/mcp",
  ])("can reach %s", (address) => expect(webAICanReach(address)).toBe(true));
});
