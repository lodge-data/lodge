import { defineText, type LocalizedText } from "@/lib/i18n";

export interface TourStep {
  id: string;
  /** CSS selector for the element to spotlight; none centres the card. */
  target?: string;
  /** Selector of the nav item clicked first when the target is not on screen,
   * so the tour opens a place exactly the way the person would. */
  via?: string;
  /** Clicking the spotlit element moves the tour on (it stays clickable). */
  advanceOnClick?: boolean;
  /** Skipped quietly when the target never appears (hidden by role or state). */
  optional?: boolean;
  /** Points at something a phone keeps closed, so a phone passes it over. */
  wideOnly?: boolean;
  /** About the app the AI made: opened again when it is not on screen, and
   * left out when there is no app. */
  app?: boolean;
  /** The app the AI made is put back on screen, if there is one, before the
   * target is looked for. */
  reopensApp?: boolean;
  /** Only when the AI they chose is the one here (true) or elsewhere (false). */
  chatHere?: boolean;
  /** Clicked once when it appears, so the step shows what is behind it. */
  opens?: boolean;
  /** Puts the card in the corner, clear of a target that fills the page. */
  corner?: boolean;
  /** A clay picture over the text (public/welcome/clay/portrait-*.webp). */
  picture?: string;
  title: LocalizedText;
  body: LocalizedText;
}

const LIBRARY_NAV = '[data-tour="nav-workspace"]';
const DATA_MAP_NAV = '[data-tour="nav-studio"]';
/** The rail shows Setup only while setup is unfinished. */
export const SETUP_NAV = '[data-tour="nav-setup"]';

export const TOUR_STEPS: readonly TourStep[] = [
  {
    id: "welcome",
    title: defineText("Welcome to Lodge"),
    body: defineText(
      "Lodge keeps everything your team knows in one place, and an AI helper does the busy work. This quick tour shows you around. It takes about a minute.",
    ),
  },
  {
    id: "places",
    target: '[data-tour="project-nav"]',
    title: defineText("Your project's main places"),
    body: defineText(
      "Everything in your project lives in these places. Let's visit the important ones.",
    ),
  },
  {
    id: "library",
    target: LIBRARY_NAV,
    advanceOnClick: true,
    title: defineText("Library"),
    body: defineText(
      "The Library is your filing cabinet. It holds your files, tables, docs, spreadsheets and apps. Click Library to open it.",
    ),
  },
  {
    id: "library-new",
    target: "[data-library-new]",
    wideOnly: true,
    via: LIBRARY_NAV,
    title: defineText("Add things here"),
    body: defineText(
      "Use New to upload files or start a doc, spreadsheet or app. You can also drag files straight into the Library.",
    ),
  },
  {
    id: "library-folders",
    target: "[data-library-tree]",
    wideOnly: true,
    via: LIBRARY_NAV,
    title: defineText("Folders"),
    body: defineText(
      "Shared files are for the whole team. My files are only yours until you share them.",
    ),
  },
  {
    id: "store",
    target: '[data-tour="nav-store"]',
    optional: true,
    title: defineText("App store"),
    body: defineText(
      "The App store has ready-made apps. Install one and match it to your own records, and the AI fits the rest.",
    ),
  },
  {
    id: "agent",
    target: '[data-tour="agent-composer"]',
    via: '[data-tour="open-agent-chat"]',
    optional: true,
    title: defineText("Your AI helper"),
    body: defineText(
      "Ask a question or give it a job, like \"Bring in my shop list from Google Drive.\" It can do most things you can do in Lodge, and you choose how much it may do on its own.",
    ),
  },
  {
    id: "data-map",
    target: DATA_MAP_NAV,
    advanceOnClick: true,
    title: defineText("Data Map"),
    body: defineText(
      "The Data Map keeps track of the people, places and things in your data, and how they connect. Click Data Map to open it.",
    ),
  },
  {
    id: "data-map-modes",
    target: '[data-tour="data-map-modes"]',
    via: DATA_MAP_NAV,
    title: defineText("Three ways to use it"),
    body: defineText(
      "Explore lets you look around. Design is where you choose what kinds of things your map tracks. Operate holds the buttons people press on items and the automations that run on their own.",
    ),
  },
  {
    id: "data-map-items",
    target: '[data-tour="data-map-items"]',
    via: DATA_MAP_NAV,
    title: defineText("Items, kinds and links"),
    body: defineText(
      "Each item is one real thing, like Jane Smith or Shop #4. Items are grouped into kinds, like Person or Shop. Links show how items connect: Jane works at Shop #4.",
    ),
  },
  {
    id: "connections",
    target: '[data-tour="nav-connections"]',
    title: defineText("Connections"),
    body: defineText(
      "Connect tools you already use, like Google Drive or Salesforce, so new data flows in on its own.",
    ),
  },
  {
    id: "branches",
    target: '[data-tour="branch-control"]',
    optional: true,
    title: defineText("Main and branches"),
    body: defineText(
      "Main is the live version everyone sees. A branch is a safe copy where you can try changes, then merge them into Main when they look right.",
    ),
  },
  {
    id: "setup",
    target: SETUP_NAV,
    optional: true,
    title: defineText("Your next steps"),
    body: defineText(
      "Setup shows what to do next. A good first step is adding your data.",
    ),
  },
  {
    id: "done",
    title: defineText("You're all set"),
    body: defineText(
      "You can take this tour again any time from your profile menu.",
    ),
  },
];

/** After the person's own AI built their first app. ``{value0}`` is that AI. */
export const BUILT_TOUR_STEPS: readonly TourStep[] = [
  {
    id: "built-app",
    picture: "app",
    target: '[data-tour="app"]',
    app: true,
    optional: true,
    corner: true,
    title: defineText("This is Lodge, with your app open"),
    body: defineText(
      "Everything {value0} made is in here, and you can see how it works. You don't have to build anything here yourself.",
    ),
  },
  {
    id: "built-objects",
    picture: "record",
    target: '[data-tour="data-map-items"]',
    via: DATA_MAP_NAV,
    optional: true,
    corner: true,
    title: defineText("Data Map: what your app runs on"),
    body: defineText(
      "These are the objects you watched {value0} make. Open one to see its details, where they came from and what it links to.",
    ),
  },
  {
    id: "built-files",
    picture: "contract",
    target: '[data-tour="my-files"]',
    via: LIBRARY_NAV,
    opens: true,
    optional: true,
    wideOnly: true,
    title: defineText("Library: your apps and files"),
    body: defineText(
      "Your app and the data {value0} brought in are in My files. Only you can see them until you share them.",
    ),
  },
  {
    id: "built-connections",
    picture: "plug",
    target: '[data-tour="nav-connections"]',
    optional: true,
    title: defineText("Connections: your other systems"),
    body: defineText(
      "The software you already run connects here. Ask {value0} to connect one and it walks you through it.",
    ),
  },
  {
    id: "built-branches",
    picture: "copies",
    target: '[data-tour="branch-control"]',
    optional: true,
    title: defineText("Try changes without breaking anything"),
    body: defineText(
      "Main is the version everyone uses. Ask {value0} for a test version and it works in a copy until you say it is ready.",
    ),
  },
  {
    id: "built-done-here",
    picture: "message",
    chatHere: true,
    reopensApp: true,
    target: '[data-tour="agent-composer"]',
    via: '[data-tour="open-agent-chat"]',
    title: defineText("From here, just talk to {value0}"),
    body: defineText(
      "Ask for changes to your app, a new app or answers from your data. The chat stays right here next to your work.",
    ),
  },
  {
    id: "built-done",
    picture: "message",
    chatHere: false,
    reopensApp: true,
    title: defineText("From here, just talk to {value0}"),
    body: defineText(
      "Ask {value0} for changes, new apps or answers from your data, the same way you just did. Open Lodge to use your apps or see what changed.",
    ),
  },
];
