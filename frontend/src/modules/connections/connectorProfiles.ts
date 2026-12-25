import { defineText, type LocalizedText } from "@/lib/i18n";
import { COMMUNICATION_CONNECTOR_PROFILES } from "./connectorProfilesCommunication";
import { ENTERPRISE_CONNECTOR_PROFILES } from "./connectorProfilesEnterprise";

export type ConnectorCategory =
  | "files"
  | "communication"
  | "crm_sales"
  | "work_management"
  | "enterprise"
  | "finance"
  | "signatures"
  | "data_engineering"
  | "sports"
  | "public_data"
  | "markets"
  | "research"
  | "lodge";

export interface ConnectorProfile {
  category: ConnectorCategory;
  /** One line, under 70 chars, what it does for you. */
  tagline: LocalizedText;
  /** 2-3 sentences, plain words, what connecting gives a team and typical uses. */
  description: LocalizedText;
  /** Each thing Lodge reads or brings in, as short noun phrases. */
  reads: LocalizedText[];
  /** Who makes the service. */
  madeBy: string;
}

export const CONNECTOR_PROFILES: Record<string, ConnectorProfile> = {
  ...COMMUNICATION_CONNECTOR_PROFILES,
  ...ENTERPRISE_CONNECTOR_PROFILES,
  airtable: {
    category: "work_management",
    tagline: defineText("See which Airtable bases you can reach"),
    description: defineText(
      "Connect an Airtable account to list the bases it can open. Pick specific bases or take them all, up to a limit you set. Lodge brings in the base list only, not the records inside them. If you allow it, Lodge can also create and update records in those bases.",
    ),
    reads: [defineText("Bases your token can open")],
    madeBy: "Airtable",
  },
  arxiv: {
    category: "research",
    tagline: defineText("Pull research papers from arXiv by topic"),
    description: defineText(
      "Search arXiv by keyword, category, or year range and bring the matching preprints into Lodge. Use it to keep a library of papers on a subject you follow. No account is needed.",
    ),
    reads: [
      defineText("Paper titles and abstracts"),
      defineText("Authors and categories"),
      defineText("Paper PDFs"),
    ],
    madeBy: "Cornell University",
  },
  asana: {
    category: "work_management",
    tagline: defineText("Bring in Asana tasks and add or update them"),
    description: defineText(
      "Connect chosen Asana projects so your team can see their tasks, subtasks, and comments next to everything else in Lodge. Lodge can also create tasks, edit them, and post comments back to Asana.",
    ),
    reads: [
      defineText("Tasks in the projects you choose"),
      defineText("Subtasks"),
      defineText("Task comments"),
      defineText("Workspace users"),
    ],
    madeBy: "Asana",
  },
  azure_blob: {
    category: "files",
    tagline: defineText("Bring in files from an Azure storage container"),
    description: defineText(
      "Connect an Azure Blob Storage container and Lodge reads the files in it. Limit it to one folder path if you like. Good for contracts, reports, and exports your team already keeps in Azure.",
    ),
    reads: [
      defineText("Files in the container you choose"),
      defineText("Files under a folder path you set"),
    ],
    madeBy: "Microsoft",
  },
  bluesky: {
    category: "research",
    tagline: defineText("Follow public posts from chosen Bluesky accounts"),
    description: defineText(
      "Enter the Bluesky handles you want to watch and Lodge collects their public posts. Use it to track what organizations or people are saying. No account is needed.",
    ),
    reads: [defineText("Public posts from the handles you list")],
    madeBy: "Bluesky",
  },
  clinicaltrials_gov: {
    category: "public_data",
    tagline: defineText("Find clinical trials from ClinicalTrials.gov"),
    description: defineText(
      "Search the public clinical trial registry by condition, drug, or any search term. Lodge brings in the matching studies as tables. No account is needed.",
    ),
    reads: [defineText("Studies that match your search"), defineText("Study details")],
    madeBy: "U.S. National Library of Medicine",
  },
  coinbase_market_data: {
    category: "markets",
    tagline: defineText("Capture live crypto prices from Coinbase"),
    description: defineText(
      "Listen to Coinbase's public price feed for the markets you pick, for a short time on each run. Use it to keep a record of live crypto prices and trades. No account is needed.",
    ),
    reads: [
      defineText("Live prices for the markets you pick"),
      defineText("Trades and order book updates"),
    ],
    madeBy: "Coinbase",
  },
  coingecko: {
    category: "markets",
    tagline: defineText("Track crypto price history from CoinGecko"),
    description: defineText(
      "Pick the coins and the currency you care about and Lodge keeps their price history up to date. Useful for charts and reports. No account is needed.",
    ),
    reads: [
      defineText("Price history for the coins you pick"),
      defineText("Market caps and trading volume"),
    ],
    madeBy: "CoinGecko",
  },
  college_basketball_data: {
    category: "sports",
    tagline: defineText("College basketball teams, games, and stats"),
    description: defineText(
      "Connect your CollegeBasketballData.com key to bring in teams, games, ratings, player stats, and recruiting. Choose the season, conference, or team you want. Use it to scout opponents and track your own program.",
    ),
    reads: [
      defineText("Teams and games"),
      defineText("Ratings and rankings"),
      defineText("Player and team stats"),
      defineText("Recruiting and draft data"),
    ],
    madeBy: "CollegeBasketballData.com",
  },
  college_football_data: {
    category: "sports",
    tagline: defineText("College football teams, games, and stats"),
    description: defineText(
      "Connect your CollegeFootballData.com key to bring in teams, games, ratings, player stats, and recruiting. Choose the season, conference, or team you want. Use it to scout opponents and track your own program.",
    ),
    reads: [
      defineText("Teams and games"),
      defineText("Ratings and rankings"),
      defineText("Player and team stats"),
      defineText("Recruiting and draft data"),
    ],
    madeBy: "CollegeFootballData.com",
  },
  courtlistener_recap: {
    category: "public_data",
    tagline: defineText("Court dockets and filings from CourtListener"),
    description: defineText(
      "Connect a CourtListener token to bring in federal court cases from the RECAP archive. Search by court, case name, or docket number. Use it to follow litigation that matters to your clients.",
    ),
    reads: [
      defineText("Dockets and docket entries"),
      defineText("Filed documents"),
      defineText("Parties and attorneys"),
    ],
    madeBy: "Free Law Project",
  },
  docusign: {
    category: "signatures",
    tagline: defineText("Track DocuSign envelopes and send from templates"),
    description: defineText(
      "Sign in to DocuSign and Lodge follows your envelopes, the people who sign them, and each signing status. It can keep the signed PDFs and receive DocuSign updates as they happen. Your team can send envelopes from a template or void one that was sent.",
    ),
    reads: [
      defineText("Envelopes and their status"),
      defineText("Signers and recipients"),
      defineText("Signed documents"),
    ],
    madeBy: "DocuSign",
  },
  dropbox_sign: {
    category: "signatures",
    tagline: defineText("Track Dropbox Sign requests and send from templates"),
    description: defineText(
      "Connect a Dropbox Sign API key and Lodge follows your signature requests, the people who sign, and each status. It can keep the signed PDFs and receive Dropbox Sign updates as they happen. Your team can send requests from a template or cancel one that is not finished.",
    ),
    reads: [
      defineText("Signature requests and their status"),
      defineText("Signers"),
      defineText("Signed documents"),
    ],
    madeBy: "Dropbox",
  },
  epicor: {
    category: "data_engineering",
    tagline: defineText("Pull shop data from Epicor Kinetic"),
    description: defineText(
      "Point Lodge at an Epicor Kinetic query and it reads the rows that query returns on a schedule. Lodge can also receive signed event messages from Epicor. Use it to bring production and order data next to the rest of your work.",
    ),
    reads: [
      defineText("Rows from an Epicor query you name"),
      defineText("Signed event messages from Epicor"),
    ],
    madeBy: "Epicor",
  },
  espn: {
    category: "sports",
    tagline: defineText("Games, plays, and box scores across major sports"),
    description: defineText(
      "Pick a league, then name whole seasons, list ESPN game IDs, or give a date range. For a season, Lodge finds every team, its roster, and every game on its schedule. Each game comes with its teams, final score, and venue, plus every play, each player's box score, and ESPN's win probability where ESPN publishes them. Works for college and pro basketball, football, baseball, hockey, and soccer. No account is needed.",
    ),
    reads: [
      defineText("Every play of each game"),
      defineText("Teams, final score, and venue for each game"),
      defineText("Player box scores and win probability"),
      defineText("Every team in a season, with its conference and roster"),
    ],
    madeBy: "ESPN",
  },
  firecrawl: {
    category: "data_engineering",
    tagline: defineText("Collect text and data from web pages"),
    description: defineText(
      "Connect Firecrawl to read web pages, search the web, or crawl a whole site. It can also pull structured fields out of pages using a layout you define. Use it to monitor competitors, listings, or any public site.",
    ),
    reads: [
      defineText("Page text from the URLs you list"),
      defineText("Web search results"),
      defineText("Pages found by crawling a site"),
      defineText("Fields extracted from pages"),
    ],
    madeBy: "Firecrawl",
  },
  fred: {
    category: "public_data",
    tagline: defineText("Economic data series from the St. Louis Fed"),
    description: defineText(
      "Name the FRED data series you follow, such as interest rates or inflation, and Lodge keeps their values up to date. Connect your free FRED key. Use it for charts and reports.",
    ),
    reads: [defineText("Values for the series you pick"), defineText("Series details")],
    madeBy: "Federal Reserve Bank of St. Louis",
  },
  gdelt: {
    category: "public_data",
    tagline: defineText("News articles from around the world"),
    description: defineText(
      "Enter search queries and Lodge brings in the news articles that match from the GDELT news index. Pick how far back to look. Use it to track coverage of a company, place, or topic. No account is needed.",
    ),
    reads: [defineText("Articles matching your queries"), defineText("Publisher and date")],
    madeBy: "The GDELT Project",
  },
  github: {
    category: "work_management",
    tagline: defineText("Bring in GitHub issues and pull requests"),
    description: defineText(
      "Sign in to GitHub and choose repositories. Lodge brings in their issues and pull requests so your team can see engineering work next to everything else. Closed items are optional.",
    ),
    reads: [
      defineText("Issues in the repositories you choose"),
      defineText("Pull requests"),
      defineText("Comment counts and labels"),
    ],
    madeBy: "GitHub",
  },
  gmail: {
    category: "communication",
    tagline: defineText("Bring in email threads from a Gmail inbox"),
    description: defineText(
      "Lodge reads email threads that match your search or labels. Enable sending to let approved actions send mail through this Gmail login.",
    ),
    reads: [
      defineText("Email threads matching your search or labels"),
      defineText("Labels"),
      defineText("Message text and senders"),
    ],
    madeBy: "Google",
  },
  google_calendar: {
    category: "communication",
    tagline: defineText("Read your calendars and add or change events"),
    description: defineText(
      "Sign in to Google and choose which calendars to connect. Lodge brings in their events so your team sees meetings next to the work. It can also create, edit, and cancel events.",
    ),
    reads: [
      defineText("Events on the calendars you choose"),
      defineText("Attendees and times"),
    ],
    madeBy: "Google",
  },
  google_directory: {
    category: "communication",
    tagline: defineText("Your company's staff list from Google Workspace"),
    description: defineText(
      "Sign in with a Google Workspace admin account and Lodge brings in your staff directory. Use it to keep people in Lodge matched to real employees and see who has left.",
    ),
    reads: [
      defineText("Staff names and emails"),
      defineText("Account status"),
      defineText("Departments and email aliases"),
    ],
    madeBy: "Google",
  },
  google_drive: {
    category: "files",
    tagline: defineText("Search and read files from Google Drive"),
    description: defineText(
      "Sign in to Google and pick a folder or shared drive. Lodge reads the documents, PDFs, and spreadsheets inside so your team can search and cite them. Your team can also add, change, and move rows in Google Sheets.",
    ),
    reads: [
      defineText("Files and folders you choose"),
      defineText("Documents and PDFs"),
      defineText("Spreadsheet rows"),
    ],
    madeBy: "Google",
  },
  hackernews: {
    category: "research",
    tagline: defineText("Top stories from Hacker News"),
    description: defineText(
      "Pick which Hacker News lists to follow, such as top or newest stories, and Lodge keeps the current rankings. Use it to watch what the tech world is talking about. No account is needed.",
    ),
    reads: [defineText("Ranked stories"), defineText("Scores and comment counts")],
    madeBy: "Y Combinator",
  },
  http_dataset: {
    category: "data_engineering",
    tagline: defineText("Load a data file from any web address"),
    description: defineText(
      "Give Lodge the web address of a CSV, JSON, or web page table and it loads the rows on a schedule. It can page through large results and sign in with a key or password when the site needs one.",
    ),
    reads: [
      defineText("Rows from the web address you give"),
      defineText("Every page of a paged feed"),
    ],
    madeBy: "Lodge",
  },
  hubspot: {
    category: "crm_sales",
    tagline: defineText("Sync HubSpot contacts, companies, and deals"),
    description: defineText(
      "Sign in to HubSpot and Lodge keeps your CRM records up to date next to your other data. Your team can also add or update contacts, companies, and deals and log notes from Lodge.",
    ),
    reads: [
      defineText("Contacts"),
      defineText("Companies"),
      defineText("Deals"),
      defineText("Notes"),
      defineText("Record owners"),
    ],
    madeBy: "HubSpot",
  },
  hyperliquid_market_data: {
    category: "markets",
    tagline: defineText("Capture live prices from Hyperliquid"),
    description: defineText(
      "Listen to Hyperliquid's public feed for the symbols you pick, for a short time on each run. Use it to keep a record of live crypto market activity. No account is needed.",
    ),
    reads: [
      defineText("Live prices for the symbols you pick"),
      defineText("Trades and order book updates"),
    ],
    madeBy: "Hyperliquid",
  },
  icloud_contacts: {
    category: "communication",
    tagline: defineText("Bring in your iCloud address book"),
    description: defineText(
      "Connect an Apple ID with an app password and Lodge reads an address book from iCloud Contacts. Use it to match the people in your documents to real contacts. If you allow it, Lodge can also add a new contact. It never overwrites an existing one.",
    ),
    reads: [
      defineText("Contact names"),
      defineText("Emails and phone numbers"),
      defineText("Companies and addresses"),
    ],
    madeBy: "Apple",
  },
  jira: {
    category: "work_management",
    tagline: defineText("Bring in Jira issues and their comments"),
    description: defineText(
      "Connect a Jira Cloud site and choose projects. Lodge brings in each issue with its full comment thread so your team can search and cite them. If you allow it, Lodge can also create an issue in a project you choose.",
    ),
    reads: [
      defineText("Issues in the projects you choose"),
      defineText("Full comment threads"),
      defineText("Issue fields and status"),
    ],
    madeBy: "Atlassian",
  },
  lodge_project_assets: {
    category: "lodge",
    tagline: defineText("Keep a list of what is in a Lodge project"),
    description: defineText(
      "Builds a running list of the documents, files, and tables in a Lodge project. You can watch for terms and look back over a set number of days. Useful for reviews and handoffs.",
    ),
    reads: [
      defineText("Documents in the project"),
      defineText("Files in the project"),
      defineText("Tables in the project"),
      defineText("Files created by agents"),
    ],
    madeBy: "Lodge",
  },
  lodge_project_operations: {
    category: "lodge",
    tagline: defineText("Watch the health of your Lodge project"),
    description: defineText(
      "Builds a running list of recent pipeline runs and data loads in a Lodge project. It flags runs that look stale so your team can spot problems early.",
    ),
    reads: [
      defineText("Recent pipeline runs"),
      defineText("Recent data loads"),
      defineText("Runs that look stale"),
    ],
    madeBy: "Lodge",
  },
  lodge_sms: {
    category: "lodge",
    tagline: defineText("Send text messages from your organization's number"),
    description: defineText(
      "Lodge sets up a texting number for your organization and pays for the messages. Nothing to copy or sign in to. Your team can text people from Lodge and replies and STOP requests are handled for you.",
    ),
    reads: [defineText("Replies and opt-outs from people you text")],
    madeBy: "Lodge",
  },
  machine_telemetry: {
    category: "data_engineering",
    tagline: defineText("Live readings from plant machines"),
    description: defineText(
      "Receive readings from a plant gateway or subscribe to your plant's message broker. Lodge keeps every message exactly as it arrived and turns them into readings by machine. Use it for monitoring and alerts.",
    ),
    reads: [
      defineText("Machine readings"),
      defineText("Plant status messages"),
      defineText("Every message as it arrived"),
    ],
    madeBy: "Lodge",
  },
  notion: {
    category: "work_management",
    tagline: defineText("Bring in Notion pages and databases"),
    description: defineText(
      "Sign in to Notion and Lodge reads the pages and databases your integration can see. Your team can then search your notes and wikis with everything else. If you allow it, Lodge can also create a page under a page shared with the integration.",
    ),
    reads: [
      defineText("Pages"),
      defineText("Databases"),
      defineText("Workspace users"),
    ],
    madeBy: "Notion",
  },
  nws: {
    category: "public_data",
    tagline: defineText("Weather alerts and forecast zones"),
    description: defineText(
      "Pull the weather alerts in effect right now for the states you pick, with the areas they cover. Use it to see which sites or crews a storm could hit. No account is needed.",
    ),
    reads: [
      defineText("Active weather alerts"),
      defineText("Areas each alert covers"),
      defineText("Forecast and county zones"),
    ],
    madeBy: "U.S. National Weather Service",
  },
  onedrive: {
    category: "files",
    tagline: defineText("Search and read files from OneDrive"),
    description: defineText(
      "Sign in to Microsoft and pick a folder or drive. Lodge reads the documents, PDFs, and spreadsheets inside so your team can search and cite them. If you allow it, Lodge can also create a folder in the drive you picked.",
    ),
    reads: [
      defineText("Files and folders you choose"),
      defineText("Documents and PDFs"),
      defineText("Spreadsheets"),
    ],
    madeBy: "Microsoft",
  },
  openalex: {
    category: "research",
    tagline: defineText("Find scholarly papers on OpenAlex"),
    description: defineText(
      "Search OpenAlex by topic, institution, or year and bring in the matching papers. Lodge can also map authors and institutions so you see who works with whom. No account is needed.",
    ),
    reads: [
      defineText("Papers matching your search"),
      defineText("Authors and institutions"),
      defineText("Topics and citations"),
    ],
    madeBy: "OurResearch",
  },
  openfda: {
    category: "public_data",
    tagline: defineText("FDA drug safety reports and labels"),
    description: defineText(
      "Name the drugs you follow and Lodge brings in side effect reports, official labels, and approval records from openFDA. Use it for safety reviews and regulatory research.",
    ),
    reads: [
      defineText("Adverse event reports"),
      defineText("Drug labels"),
      defineText("Drug approval records"),
    ],
    madeBy: "U.S. Food and Drug Administration",
  },
  paperless_parts: {
    category: "data_engineering",
    tagline: defineText("Bring in quotes and orders from Paperless Parts"),
    description: defineText(
      "Connect a Paperless Parts token and Lodge reads your quotes and orders. It can also receive signed event messages the moment something changes. If you allow it, Lodge can also update the status of a quote revision.",
    ),
    reads: [
      defineText("Quotes"),
      defineText("Orders"),
      defineText("Signed event messages"),
    ],
    madeBy: "Paperless Parts",
  },
  postgres_readonly: {
    category: "data_engineering",
    tagline: defineText("Read tables from a PostgreSQL database"),
    description: defineText(
      "Connect a PostgreSQL database and choose the tables to bring in. Lodge reads the rows and never changes your database. Good for company systems that keep their data in Postgres.",
    ),
    reads: [defineText("Rows from the tables you choose")],
    madeBy: "PostgreSQL community",
  },
  quickbooks: {
    category: "finance",
    tagline: defineText("Sync QuickBooks books and add entries"),
    description: defineText(
      "Sign in to QuickBooks Online and Lodge keeps your customers, vendors, invoices, bills, and other records up to date. Your team can also create and change records from Lodge.",
    ),
    reads: [
      defineText("Customers and vendors"),
      defineText("Invoices, bills, and payments"),
      defineText("Accounts and journal entries"),
      defineText("Products, classes, and departments"),
      defineText("Tax codes and tax rates"),
    ],
    madeBy: "Intuit",
  },
  reddit: {
    category: "research",
    tagline: defineText("Top posts from chosen subreddits"),
    description: defineText(
      "Name the subreddits to follow and Lodge keeps their current posts by hot, new, or top. Use it to watch a community or topic. No account is needed.",
    ),
    reads: [defineText("Posts in the subreddits you pick"), defineText("Scores and comment counts")],
    madeBy: "Reddit",
  },
  rss_atom: {
    category: "research",
    tagline: defineText("Follow news and blog feeds"),
    description: defineText(
      "Give Lodge the address of any RSS or Atom feed, or a table of feed addresses, and it brings in new entries as they appear. Use it to follow blogs, news, and press releases. No account is needed.",
    ),
    reads: [defineText("Feed entries"), defineText("Titles, links, and dates")],
    madeBy: "Lodge",
  },
  s3: {
    category: "files",
    tagline: defineText("Bring in files from an Amazon S3 bucket"),
    description: defineText(
      "Connect an S3 bucket with an access key and Lodge reads the files in it. Limit it to one folder path if you like. Good for contracts, reports, and exports your team keeps in AWS.",
    ),
    reads: [
      defineText("Files in the bucket you choose"),
      defineText("Files under a folder path you set"),
    ],
    madeBy: "Amazon Web Services",
  },
  salesloft: {
    category: "crm_sales",
    tagline: defineText("Sync Salesloft people and manage cadences"),
    description: defineText(
      "Sign in to Salesloft and Lodge keeps your people, accounts, and cadences up to date. Your team can add or remove people from a cadence and update person records from Lodge.",
    ),
    reads: [
      defineText("People"),
      defineText("Accounts"),
      defineText("Cadences and who is in them"),
      defineText("Email and call activity"),
    ],
    madeBy: "Salesloft",
  },
  sec_edgar: {
    category: "public_data",
    tagline: defineText("Public company filings from the SEC"),
    description: defineText(
      "Enter company identifiers and Lodge brings in their filings, such as annual and quarterly reports. Narrow it to the filing types you want. No account is needed.",
    ),
    reads: [defineText("Filings for the companies you list"), defineText("Filing dates and types")],
    madeBy: "U.S. Securities and Exchange Commission",
  },
  slack: {
    category: "communication",
    tagline: defineText("Read Slack channels and send messages"),
    description: defineText(
      "Connect a Slack app token and choose channels. Lodge reads their messages and thread replies so your team can search and cite conversations. Lodge can also post messages and alerts to channels or people.",
    ),
    reads: [
      defineText("Messages in the channels you choose"),
      defineText("Thread replies"),
    ],
    madeBy: "Slack",
  },
  sysml_v2: {
    category: "data_engineering",
    tagline: defineText("Bring in SysML v2 engineering models"),
    description: defineText(
      "Connect a SysML v2 model server or upload a JSON export. Lodge reads the model's elements so your team can search and link parts of a system design.",
    ),
    reads: [defineText("Model elements"), defineText("Model relationships")],
    madeBy: "Object Management Group",
  },
  usgs_earthquakes: {
    category: "public_data",
    tagline: defineText("Recent earthquakes from the USGS"),
    description: defineText(
      "Pull recent earthquakes worldwide for the window you pick, from the past hour to the past month. Locations come ready for maps. No account is needed.",
    ),
    reads: [
      defineText("Earthquakes in the window you pick"),
      defineText("Magnitude, depth, and location"),
    ],
    madeBy: "U.S. Geological Survey",
  },
  web_pages: {
    category: "data_engineering",
    tagline: defineText("Collect text from a list of web pages"),
    description: defineText(
      "Give Lodge a list of web addresses and it reads the text of each page. Pages that block simple readers are retried with a full browser. Use it to track pages that change.",
    ),
    reads: [defineText("Text of the pages you list")],
    madeBy: "Lodge",
  },
  wikidata: {
    category: "public_data",
    tagline: defineText("Facts from Wikidata with your own query"),
    description: defineText(
      "Write a SPARQL query and Lodge brings in the rows it returns from Wikidata. Use it to pull lists of companies, places, or people with their facts. No account is needed.",
    ),
    reads: [defineText("Rows returned by your query")],
    madeBy: "Wikimedia Foundation",
  },
  yahoo_finance: {
    category: "markets",
    tagline: defineText("Daily stock price history from Yahoo Finance"),
    description: defineText(
      "Enter ticker symbols and Lodge keeps their price history up to date, as open, high, low, close, and volume. Pick the range and bar size. No account is needed.",
    ),
    reads: [defineText("Price bars for the tickers you pick"), defineText("Trading volume")],
    madeBy: "Yahoo",
  },
  yahoo_finance_live_market_data: {
    category: "markets",
    tagline: defineText("Current stock quotes from Yahoo Finance"),
    description: defineText(
      "Enter ticker symbols and Lodge captures their current quotes for a short window on each run. Use it to keep a record of intraday prices. No account is needed.",
    ),
    reads: [defineText("Current quotes for the symbols you pick")],
    madeBy: "Yahoo",
  },
  zoominfo: {
    category: "crm_sales",
    tagline: defineText("Run ZoomInfo searches and enrich contacts"),
    description: defineText(
      "Connect a ZoomInfo account and save searches for people or companies. Lodge brings the results in as tables. Your team can also look up details for chosen contacts, which spends one ZoomInfo credit each.",
    ),
    reads: [
      defineText("Contacts from your saved searches"),
      defineText("Companies from your saved searches"),
    ],
    madeBy: "ZoomInfo",
  },
};

export { CONNECTOR_WRITE_ACTION_LABELS, WRITE_ACTION_LABELS } from "./connectorWriteActionLabels";
