# Text messaging (Twilio SMS and Lodge texting)

Lodge can text people and read their replies. There are two ways to connect,
and both appear in the connector library:

- **Twilio SMS** sends from your own Twilio account. You pay Twilio directly.
- **Lodge texting** sends from a number Lodge set up for your organization, and
  Lodge pays for the messages. It appears as available only after Lodge turns it
  on for your organization.

Either connection can be owned by one person, shared with selected projects, or
shared with the whole organization, through the normal
[connected-account sharing](account-access.md).

## Connect your own Twilio account

The setup window shows these steps beside the form, with a link that opens the
Twilio Console.

1. Sign in to Twilio with the **Open the Twilio Console** link.
2. Open **Messaging**, then **Services**, and copy the SID of the service you
   text from (it starts with `MG`) into **Send from**. If you text from one
   number instead, enter that number in international format, like
   `+15551234567`.
3. Select **Continue**. On the Console home page, under **Account Info**, copy
   the **Account SID** (it starts with `AC`) into **Account SID**.
4. Next to **Auth Token**, select **Show**, and copy it into **Auth token**.
5. Choose who may use the connection, review, and connect.

After you connect, Lodge shows **Finish setting up**. Select **Set it up for
me** and Lodge points your messaging service (or number) at Lodge, so replies
reach Lodge and anyone who replies STOP is never texted again. You can do it by
hand instead: the window shows the exact URL to paste and where. You can reopen
this step any time from the project's **Connections** page with **Finish
setup**.

Replies need Lodge on a public HTTPS address. A local development Lodge says so
in this step instead of offering it.

## Connect Lodge texting

1. In the connector library, choose **Lodge texting**. If your organization does
   not have it yet, the window says so before you fill anything in.
2. Give the connection a name and connect. There is nothing to copy. Project
   members who can use connectors can text through it.
3. Select **Set it up for me** on the **Finish setting up** step.

## Sending texts

Texts are sent by **Write to a connected app**, either as an object action or
as a pipeline step. Choose the connection, the record type **Message**, and
**Create**. The record carries:

| Field | Meaning |
|---|---|
| `to` | The recipient, in international format, like `+15551234567`. |
| `body` | Up to 1,600 characters. Long texts are split into segments; Twilio bills per segment. |
| `media_urls` | Optional list of up to 10 public HTTPS links to pictures (MMS). |

Lodge refuses to text anyone who replied STOP to that sender until they reply
START. If Twilio reports that a recipient opted out (error 21610), Lodge records
it the same way. Writes are replay-safe: if Twilio does not answer, a retry looks
for the message first and never texts the person twice.

Message history (sent and received, with delivery status) is read into a
**Twilio SMS messages** table; replies and delivery updates arrive in a **Twilio
SMS events** table.

## For Lodge administrators: turning on Lodge texting

Lodge texting gives each organization its own Twilio subaccount. US carriers
register the organization (not Lodge) as the sender under A2P 10DLC, and Twilio
routes replies per messaging service, so a shared number cannot be used.

1. Once for Lodge, create a **Primary Business Profile** in **Trust Hub** with
   business type **ISV Reseller or Partner** and wait for approval.
2. In Lodge's Twilio account, create a subaccount named after the organization.
3. In that subaccount, buy a number, create a messaging service under
   **Messaging > Services**, and add the number to its **Sender Pool**.
4. Under **Messaging > Regulatory Compliance**, register a **Low-Volume Standard**
   brand, then a **LOW_VOLUME** campaign on that messaging service.
5. STOP and START work by default. **Advanced Opt-Out** is optional and lets
   you customize replies. Turning off opt-out handling requires Twilio Support.
6. In Lodge, open **Admin**, then the organization's settings, and select **Set up
   Lodge texting**. Enter the subaccount SID, auth token, and messaging service
   SID, then the amount Lodge includes each month and what happens after it is
   used: pause texting until next month, or keep texting and bill the extra at
   Twilio's cost.

Lodge reserves an estimate for each message before sending and settles it to the
price Twilio reports within minutes. Usage appears on the organization's monthly
invoice as **Lodge-funded SMS**. A message Twilio refused costs nothing; a
message whose outcome Twilio never reported is charged at the estimate after 24
hours.
