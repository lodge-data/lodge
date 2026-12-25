# WhatsApp Business

Lodge can message people on WhatsApp from your business number, read what
they send back, and stop messaging anyone who replies STOP. It connects
directly to Meta's WhatsApp Cloud API with your own Meta app, and you pay Meta
for messages.

The connection reads your approved message templates and your business phone
numbers into tables. Incoming messages and delivery updates arrive in a
**WhatsApp Business events** table from the moment incoming messages are set
up. Meta offers no message-history API, so conversations from before that
point are not imported.

## Before you start

You need a Meta app with the WhatsApp product added, a business phone number
registered in WhatsApp Manager, and admin access to the Meta Business account
that owns them. A number used with the Cloud API cannot also be used in the
regular WhatsApp or WhatsApp Business app.

## Connect

The setup window shows these steps beside the form, with a link that opens
your Meta apps.

1. Open your Meta apps and choose the app that has WhatsApp added. Open
   **WhatsApp**, then **API Setup**.
2. Copy the **Phone number ID** of the number you send from into **Phone
   number ID**, and the **WhatsApp Business Account ID** into **WhatsApp
   Business Account ID**. Select **Continue**.
3. In Meta **Business settings**, open **System users**, add a system user (or
   choose one), assign it your app and your WhatsApp account, and generate a
   token with `whatsapp_business_messaging` and
   `whatsapp_business_management`. Paste it into **Access token**.
4. Back in the app, open **App settings**, then **Basic**. Select **Show** next
   to **App secret** and copy it into **App secret**. Lodge uses it to check
   that every incoming message really comes from Meta.
5. Choose who may use the connection, tick the messages Lodge may send, review,
   and connect.

Lodge checks that the phone number belongs to the WhatsApp Business Account
before it saves the connection.

## Receive messages and STOP requests

After you connect, Lodge shows **Finish setting up**. Select **Set it up for
me** and Lodge subscribes your WhatsApp Business Account to your app (if it is
not already) and points this phone number's webhook at Lodge. Meta then sends
incoming messages and delivery updates for that number to Lodge. Other numbers
on the same app are unaffected.

To do it by hand instead, open your Meta app, then **WhatsApp**, then
**Configuration**. Paste the URL the window shows into **Callback URL**, enter
the verify token it shows, select **Verify and save**, and subscribe the
**messages** field. This sets your app's default webhook, which Meta uses for
every number that has no number-level webhook of its own.

You can reopen this step any time from the project's **Connections** page with
**Finish setup**. Incoming messages need Lodge on a public HTTPS address. A
local development Lodge says so in this step instead of offering it.

Anyone who replies STOP (or UNSUBSCRIBE, CANCEL, END, QUIT, STOPALL, OPTOUT)
is recorded as opted out of this number, and Lodge refuses to message them
until they reply START. The opt-out is recorded in the same step that stores
their message, so it holds even if later processing is delayed.

## Sending messages

Messages are sent by **Write to a connected app**, either as an object action
or as a pipeline step. WhatsApp has two kinds, granted separately:

| Record type | Grant | When it is delivered |
|---|---|---|
| **Message** (WhatsApp reply) | Send WhatsApp replies | Only within 24 hours of the person's last message to you |
| **TemplateMessage** | Send WhatsApp template messages | Any time, using a template Meta approved |

A reply carries:

| Field | Meaning |
|---|---|
| `to` | The recipient in international format, like `+15551234567` |
| `body` | Up to 4,096 characters |

A template message carries:

| Field | Meaning |
|---|---|
| `to` | The recipient in international format, like `+15551234567` |
| `template` | The template's name as WhatsApp Manager shows it, like `appointment_reminder` |
| `language` | The template's language code, like `en_US` |
| `parameters` | Optional values for the template's `{{1}}`, `{{2}}`, ... placeholders, one per line, in order |

Numbers must include the leading `+` and country code. Lodge refuses a number
without them rather than guess its country. If a reply is sent more than 24
hours after the person last wrote, Meta refuses it and Lodge says to send a
template message instead.

Meta documents no idempotency key and no way to look up a sent message, so a
send whose outcome is uncertain (Meta did not answer) is never repeated
automatically. Check the person's WhatsApp conversation, or the delivery
updates in the events table, before starting a new send. A send Meta refused
outright, or that never reached Meta, can be submitted again.

Meta's messaging fees, template approval, and quality rules apply. See
[WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api)
and [pricing](https://developers.facebook.com/docs/whatsapp/pricing).
