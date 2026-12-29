import { defineText, type LocalizedText } from "@/lib/i18n";

/** Plain labels for write actions, keyed `${record_type}:${operation}`. */
export const WRITE_ACTION_LABELS: Record<string, LocalizedText> = {
  "Record:create": defineText("Create an Airtable record"),
  "Record:update": defineText("Update an Airtable record"),
  "Object:create": defineText("Upload a new object"),
  "Object:update": defineText("Replace an existing object"),
  "Post:create": defineText("Publish a text post"),
  "Issue:create": defineText("Create an issue"),
  "Alias:create": defineText("Add a mailbox alias for a directory user"),
  "Page:create": defineText("Create a Notion page"),
  "Folder:create": defineText("Create a OneDrive folder"),
  "RequisitionHeader:create": defineText(
    "Create a purchase requisition header",
  ),
  "Quote:update": defineText("Update a quote"),
  "Case:create": defineText("Open a Salesforce case"),
  "Incident:create": defineText("Create a ServiceNow incident"),
  "Element:create": defineText("Create an element in a new commit"),
  "Label:update": defineText("Update a Wikidata item label"),
  "CustomObject:update": defineText("Update fields on a Workday custom object"),
  "Task:create": defineText("Create a task in Asana"),
  "Task:update": defineText("Change an Asana task"),
  "Story:create": defineText("Comment on an Asana task"),
  "Envelope:create": defineText("Send a document to sign from a template"),
  "Envelope:update": defineText("Void a sent envelope"),
  "SignatureRequest:create": defineText(
    "Send a document to sign from a template",
  ),
  "SignatureRequest:update": defineText(
    "Cancel an unfinished signature request",
  ),
  "Event:create": defineText("Add an event to a calendar"),
  "Event:update": defineText("Change a calendar event"),
  "Event:cancel": defineText("Cancel a calendar event"),
  "Row:create": defineText("Insert a row in the selected table"),
  "Row:update": defineText("Change a row in a Google Sheet"),
  "Row:move": defineText("Move a row to another tab in a Google Sheet"),
  "Company:create": defineText("Create a company in HubSpot"),
  "Company:update": defineText("Change a company in HubSpot"),
  "Contact:create": defineText("Create a contact in HubSpot"),
  "Contact:update": defineText("Change a contact in HubSpot"),
  "Contact:enrich": defineText(
    "Spend ZoomInfo credits to look up contact details",
  ),
  "Deal:create": defineText("Create a deal in HubSpot"),
  "Deal:update": defineText("Change a deal in HubSpot"),
  "Note:create": defineText("Add a note to a HubSpot record"),
  "Message:create": defineText("Send a message or text"),
  "Message:update": defineText("Edit a Slack message"),
  "CadenceMembership:create": defineText("Add a person to a Salesloft cadence"),
  "CadenceMembership:remove": defineText(
    "Remove a person from a cadence (history kept)",
  ),
  "Person:create": defineText("Create a person in Salesloft"),
  "Person:update": defineText("Change a person in Salesloft"),
  "Account:create": defineText("Create an account in QuickBooks"),
  "Account:update": defineText("Change an account in QuickBooks"),
  "Vendor:create": defineText("Create a vendor in QuickBooks"),
  "Vendor:update": defineText("Change a vendor in QuickBooks"),
  "Customer:create": defineText("Create a customer in QuickBooks"),
  "Customer:update": defineText("Change a customer in QuickBooks"),
  "Item:create": defineText("Create a product or service in QuickBooks"),
  "Item:update": defineText("Change a product or service in QuickBooks"),
  "Class:create": defineText("Create a class in QuickBooks"),
  "Class:update": defineText("Change a class in QuickBooks"),
  "Department:create": defineText("Create a department in QuickBooks"),
  "Department:update": defineText("Change a department in QuickBooks"),
  "Purchase:create": defineText("Create an expense in QuickBooks"),
  "Purchase:update": defineText("Change an expense in QuickBooks"),
  "Bill:create": defineText("Create a bill in QuickBooks"),
  "Bill:update": defineText("Change a bill in QuickBooks"),
  "BillPayment:create": defineText("Create a bill payment in QuickBooks"),
  "BillPayment:update": defineText("Change a bill payment in QuickBooks"),
  "Invoice:create": defineText("Create an invoice in QuickBooks"),
  "Invoice:update": defineText("Change an invoice in QuickBooks"),
  "Payment:create": defineText("Create a customer payment in QuickBooks"),
  "Payment:update": defineText("Change a customer payment in QuickBooks"),
  "JournalEntry:create": defineText("Create a journal entry in QuickBooks"),
  "JournalEntry:update": defineText("Change a journal entry in QuickBooks"),
  "Deposit:create": defineText("Create a deposit in QuickBooks"),
  "Deposit:update": defineText("Change a deposit in QuickBooks"),
  "CreditMemo:create": defineText("Create a credit memo in QuickBooks"),
  "CreditMemo:update": defineText("Change a credit memo in QuickBooks"),
  "VendorCredit:create": defineText("Create a vendor credit in QuickBooks"),
  "VendorCredit:update": defineText("Change a vendor credit in QuickBooks"),
  "SalesReceipt:create": defineText("Create a sales receipt in QuickBooks"),
  "SalesReceipt:update": defineText("Change a sales receipt in QuickBooks"),
  "RefundReceipt:create": defineText("Create a refund receipt in QuickBooks"),
  "RefundReceipt:update": defineText("Change a refund receipt in QuickBooks"),
  "Transfer:create": defineText(
    "Create a transfer between accounts in QuickBooks",
  ),
  "Transfer:update": defineText(
    "Change a transfer between accounts in QuickBooks",
  ),
  "PurchaseOrder:create": defineText("Create a purchase order in QuickBooks"),
  "PurchaseOrder:update": defineText("Change a purchase order in QuickBooks"),
};

/** Labels for write actions whose record type several connectors share, keyed
 *  `${connector_type}:${record_type}:${operation}`. Checked before the shared
 *  labels so each connector says exactly what it does. */
export const CONNECTOR_WRITE_ACTION_LABELS: Record<string, LocalizedText> = {
  "google_drive:Row:create": defineText("Add a row to a Google Sheet"),
  "google_directory:User:update": defineText(
    "Change staff names, organizational units and suspension",
  ),
  "epicor:Row:update": defineText(
    "Update a row through an updatable Epicor query",
  ),
  "cosmos_db:Item:create": defineText(
    "Create a document in the selected container",
  ),
  "dynamodb:Item:create": defineText("Add a new item to the selected table"),
  "icloud_contacts:Contact:create": defineText(
    "Create a contact in the selected address book",
  ),
  "netsuite:PurchaseOrder:create": defineText(
    "Create a NetSuite purchase order",
  ),
  "netsuite:PurchaseOrder:update": defineText(
    "Update the memo on a NetSuite purchase order",
  ),
  "sap_s4hana:PurchaseOrder:create": defineText("Create an SAP purchase order"),
  "quo:Message:create": defineText("Send a text message in Quo"),
  "quo:Contact:create": defineText("Create a contact in Quo"),
  "quo:Contact:update": defineText("Update a contact in Quo"),
  "quo:Task:create": defineText("Create a task in Quo"),
  "quo:Task:update": defineText("Update a task in Quo"),
  "quo:Conversation:update": defineText("Update a conversation in Quo"),
  "slack:Message:create": defineText("Post a message in a Slack channel"),
  "twilio:Message:create": defineText(
    "Send a text message from your Twilio number",
  ),
  "lodge_sms:Message:create": defineText("Send a text message from Lodge"),
  "whatsapp:Message:create": defineText("Reply to someone on WhatsApp"),
  "whatsapp:TemplateMessage:create": defineText(
    "Send an approved WhatsApp template message",
  ),
  "docusign:Envelope:create": defineText(
    "Send a DocuSign envelope from a template",
  ),
  "dropbox_sign:SignatureRequest:create": defineText(
    "Send a Dropbox Sign request from a template",
  ),
  "meta_ads:Campaign:create": defineText("Create a Meta Ads campaign"),
  "meta_ads:Campaign:update": defineText(
    "Update a Meta Ads campaign budget, name, or status",
  ),
  "meta_ads:AdSet:create": defineText("Create a Meta Ads ad set"),
  "meta_ads:AdSet:update": defineText(
    "Update a Meta Ads ad set budget, targeting, or status",
  ),
  "meta_ads:Ad:create": defineText("Create a Meta ad"),
  "meta_ads:Ad:update": defineText("Pause, activate, or edit a Meta ad"),
  "meta_ads:AdCreative:create": defineText("Create a Meta ad creative"),
  "erpnext:Document:create": defineText("Create a draft ERPNext record"),
  "erpnext:Document:submit": defineText(
    "Submit an ERPNext record and post its stock and accounting",
  ),
  "erpnext:Document:update": defineText("Update an ERPNext record"),
  "wix:Product:create": defineText("Create a Wix store product"),
  "wix:Product:update": defineText(
    "Update a Wix store product price, visibility, or details",
  ),
  "wix:Inventory:update": defineText("Update Wix product inventory"),
  "wix:OrderFulfillment:create": defineText(
    "Fulfill a Wix order and add tracking",
  ),
  "wix:OrderFulfillment:update": defineText("Update Wix order tracking"),
  "wix:Coupon:create": defineText("Create a Wix discount coupon"),
  "wix:Coupon:update": defineText("Update a Wix discount coupon"),
  "wix:Coupon:delete": defineText("Delete a Wix discount coupon"),
};

/** The plain label of a permission such as `asana.Story.create`, when it has one. */
export function writeActionText(action: string): LocalizedText | undefined {
  const [connector, record, operation] = action.split(".");
  return (
    CONNECTOR_WRITE_ACTION_LABELS[`${connector}:${record}:${operation}`] ??
    WRITE_ACTION_LABELS[`${record}:${operation}`]
  );
}
