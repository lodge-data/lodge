const LODGE_TOOL_LABELS: Record<string, string> = {
  firecrawl_map: "Map website",
  firecrawl_scrape: "Read web page",
  firecrawl_search: "Search the web",
  inspect_source: "Inspect source",
  manage_project_assets: "Update project assets",
  query_workflow_automation: "Inspect pipelines",
  read_workspace_state: "Inspect workspace state",
  run_python: "Analyze project data",
  search_project_assets: "Search project assets",
  web_search: "Search the web",
};

const CONTEXTUAL_ACTION_LABELS: Record<string, Record<string, string>> = {
  control_workflow_automation: {
    cancel_run: "Cancel pipeline run",
    get_run: "Inspect pipeline run",
    run: "Run pipeline",
    wait_for_run: "Wait for pipeline run",
  },
  query_workflow_automation: {
    get_run: "Inspect pipeline run",
    get_workflow: "Inspect pipeline",
  },
  query_project_sql: {
    catalog: "Inspect project data catalog",
    sql: "Query project data",
  },
  query_app_workspace: {
    inspect_file: "Inspect app file",
    read_diagnostics: "Inspect app diagnostics",
    read_file: "Read app file",
    read_workspace: "Inspect app workspace",
    wait_for_diagnostics: "Wait for app diagnostics",
  },
  query_ontology_workspace: {
    model: "Inspect ontology model",
    validate: "Validate ontology",
  },
};

/**
 * Derive the operator-facing purpose from the command that actually ran.
 *
 * The ordering reflects the production transcript: Lodge capability calls are
 * the strongest signal (including calls nested in Python), followed by Lodge
 * discovery, saved-result/schema inspection, and ordinary file operations.
 */
export function parseShellActivityTitle(command: string): string | null {
  const lodgeCalls = parseLodgeCalls(command);
  if (lodgeCalls.length > 0) {
    const labels = lodgeCalls.map(({ tool, action }) =>
      lodgeCallLabel(tool, action),
    );
    return combineActivityLabels(labels);
  }

  const helpTools = Array.from(
    command.matchAll(/\blodge\s+help\s+([A-Za-z0-9_:-]+)/g),
    (match) => match[1],
  );
  if (helpTools.length === 1) {
    return `Inspect ${capabilitySubject(helpTools[0])} instructions`;
  }
  if (helpTools.length > 1) return "Inspect Lodge capability instructions";
  if (/\blodge\s+tools\b/.test(command)) return "List Lodge capabilities";

  if (/\.lodge\/results\//.test(command)) return "Inspect saved Lodge result";
  if (/\.lodge\/capabilit(?:y|ies)/.test(command)) {
    return "Inspect Lodge capability schema";
  }
  if (/(?:^|[;&|\s])(rg|grep)(?:[;&|\s]|$)/.test(command)) {
    return "Search workspace files";
  }
  if (/(?:^|[;&|\s])(cat|sed|head|tail)(?:[;&|\s]|$)/.test(command)) {
    return "Read workspace files";
  }
  if (/(?:^|[;&|\s])(ls|find|tree|pwd)(?:[;&|\s]|$)/.test(command)) {
    return "Inspect workspace files";
  }
  if (/\bpython3?\b/.test(command)) {
    return shellWritesFiles(command)
      ? "Prepare workspace data"
      : "Analyze workspace data";
  }
  if (shellWritesFiles(command)) return "Update workspace files";
  return null;
}

interface ParsedLodgeCall {
  tool: string;
  action: string | null;
}

function parseLodgeCalls(command: string): ParsedLodgeCall[] {
  const matches = Array.from(
    command.matchAll(
      /(?:\blodge\s+call\s+|["']lodge["']\s*,\s*["']call["']\s*,\s*["'])([A-Za-z0-9_:-]+)/g,
    ),
  );
  const calls = matches.map((match, index) => {
    const start = match.index ?? 0;
    const end = matches[index + 1]?.index ?? command.length;
    const segment = command.slice(start, end);
    return { tool: match[1], action: parseAction(segment) };
  });
  if (calls.length === 1 && !calls[0].action) {
    calls[0].action = parseAction(command);
  }
  return calls;
}

function parseAction(value: string): string | null {
  return (
    value.match(/["']action["']\s*:\s*["']([^"']+)["']/)?.[1] ?? null
  );
}

function lodgeCallLabel(tool: string, action: string | null): string {
  if (action) {
    const contextual = CONTEXTUAL_ACTION_LABELS[tool]?.[action];
    if (contextual) return contextual;
    return humanizeCapabilityAction(action);
  }
  return LODGE_TOOL_LABELS[tool] ?? capabilityDefaultLabel(tool);
}

function humanizeCapabilityAction(action: string): string {
  const words = action.split("_").filter(Boolean);
  const first = words[0] ?? "run";
  const rest = words.slice(1).join(" ");
  const verbs: Record<string, string> = {
    get: "Inspect",
    list: "List",
    read: "Read",
    inspect: "Inspect",
    search: "Search",
    profile: "Profile",
    validate: "Validate",
    create: "Create",
    configure: "Configure",
    generate: "Create",
    materialize: "Build",
    update: "Update",
    patch: "Update",
    set: "Update",
    retire: "Retire",
    archive: "Archive",
    cancel: "Cancel",
    deprecate: "Deprecate",
    undeprecate: "Restore",
    open: "Open",
    run: "Run",
    wait: "Wait",
  };
  if (first === "wait" && words[1] === "for") {
    return `Wait for ${words.slice(2).join(" ")}`.trim();
  }
  const verb = verbs[first];
  if (verb) return `${verb}${rest ? ` ${rest}` : ""}`;
  if (action === "catalog") return "Inspect data catalog";
  if (action === "status") return "Check status";
  if (action === "sql") return "Query project data";
  if (action === "model") return "Inspect model";
  if (action === "grep") return "Search files";
  return humanizeIdentifier(action);
}

function capabilityDefaultLabel(tool: string): string {
  if (tool.startsWith("query_")) {
    return `Inspect ${capabilitySubject(tool)}`;
  }
  if (tool.startsWith("control_")) {
    return `Update ${capabilitySubject(tool)}`;
  }
  return humanizeIdentifier(tool);
}

function capabilitySubject(tool: string): string {
  return tool
    .replace(/^(?:query|control)_/, "")
    .replace(/_/g, " ")
    .replace(/\bautomation\b/, "automations");
}

function humanizeIdentifier(value: string): string {
  const cleaned = value.replace(/[_-]+/g, " ").trim();
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

function combineActivityLabels(labels: string[]): string {
  const unique = labels.filter(
    (label, index) => labels.indexOf(label) === index,
  );
  if (unique.length === 1) return unique[0];
  if (unique.length === 2) {
    return `${unique[0]} and ${lowercaseFirst(unique[1])}`;
  }
  return `Run ${unique.length} Lodge actions`;
}

function lowercaseFirst(value: string): string {
  return value.charAt(0).toLowerCase() + value.slice(1);
}

function shellWritesFiles(command: string): boolean {
  return /(?:^|[;&|\s])(touch|mkdir|cp|mv|rm|tee)(?:[;&|\s]|$)|(?:^|[^<])>{1,2}\s*[^&]|\.(?:write|write_text)\s*\(|open\([^\n]+,[^\n]*["'][aw]["']/.test(
    command,
  );
}
