import { App } from "@modelcontextprotocol/ext-apps/app-with-deps";

const app = new App({ name: "Lodge work progress", version: "1.0.0" }, {});
const items = document.getElementById("items");
const updated = document.getElementById("updated");
const error = document.getElementById("error");
let input = null;
let timer = null;
let stopped = false;
let inFlight = false;

function render(data) {
  if (!data || !Array.isArray(data.items)) throw new Error("Invalid progress response");
  items.replaceChildren();
  for (const item of data.items) {
    const row = document.createElement("li");
    const name = document.createElement("span");
    const status = document.createElement("span");
    name.className = "name";
    name.textContent = item.label;
    status.className = `status${item.state === "attention" ? " attention" : ""}`;
    status.textContent = item.message;
    if (item.counts && Number.isInteger(item.counts.done) && Number.isInteger(item.counts.total)) {
      status.textContent += ` · ${item.counts.done} / ${item.counts.total}`;
    }
    row.append(name, status);
    items.append(row);
  }
  updated.textContent = data.items.some((item) => item.state === "unknown")
    ? "Some statuses unavailable" : "Up to date";
  error.hidden = true;
}

function schedule() {
  if (!stopped && timer === null) timer = setTimeout(refresh, 15_000);
}

async function refresh() {
  timer = null;
  if (stopped) return;
  if (document.hidden || !input || inFlight) return schedule();
  inFlight = true;
  try {
    const result = await app.callServerTool({ name: "watch_lodge_work", arguments: input });
    if (result.isError) throw new Error("Progress unavailable");
    render(result.structuredContent);
  } catch {
    updated.textContent = "Not current";
    error.textContent = "Unable to refresh progress. Trying again.";
    error.hidden = false;
  } finally {
    inFlight = false;
    schedule();
  }
}

app.ontoolinput = (params) => { input = params.arguments ?? null; };
app.ontoolresult = (result) => {
  try {
    if (result.isError) throw new Error("Progress unavailable");
    render(result.structuredContent);
  } catch {
    updated.textContent = "Not current";
    error.textContent = "Unable to load progress. Trying again.";
    error.hidden = false;
  }
  schedule();
};
app.onteardown = async () => {
  stopped = true;
  if (timer !== null) clearTimeout(timer);
  return {};
};
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && !stopped) {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    void refresh();
  }
});
app.connect().catch(() => {
  updated.textContent = "Not current";
  error.textContent = "Unable to connect to progress.";
  error.hidden = false;
});
