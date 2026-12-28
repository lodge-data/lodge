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
