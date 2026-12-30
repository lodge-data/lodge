const PRIVATE_IPV4 =
  /^(0|10|127|169\.254|192\.168|172\.(1[6-9]|2\d|3[01])|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\./;
const PRIVATE_NAME = /(^|\.)(localhost|local|internal|lan|home|home\.arpa|test)$/;

/** Whether Claude, ChatGPT and Gemini can open this Lodge. They connect from
 * their own servers, so an address that only works on the person's computer or
 * network, or one without https, never answers them. */
export function webAICanReach(address: string): boolean {
  const { protocol, hostname } = new URL(address);
  if (protocol !== "https:") return false;
  // An IPv6 host keeps its brackets; a public server is practically never one.
  if (hostname.startsWith("[")) return false;
  return (
    hostname.includes(".") && !PRIVATE_IPV4.test(hostname) && !PRIVATE_NAME.test(hostname)
  );
}
