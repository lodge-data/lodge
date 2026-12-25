# Amazon DynamoDB connector

The DynamoDB connector reads the items in one table into Lodge, and can add new
items to it.

## 1. Create AWS credentials

Create an access key for an IAM user or role limited to the table. Lodge needs:

- `dynamodb:DescribeTable`, to read the table's key
- `dynamodb:Scan`, to read its items
- `dynamodb:PutItem`, only if Lodge will add items

## 2. Add the connector

In Lodge, choose **Add connector** and select **Amazon DynamoDB**.

| Field | Required | Notes |
|---|---:|---|
| AWS region | Yes | For example `us-east-1`. |
| Table | Yes | The table name. Names are case-sensitive. |
| Access key ID | Yes |  |
| Secret access key | Yes |  |
| Temporary session token | No | Only for temporary credentials. Lodge does not refresh them, so replace all three values before they expire. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. The items go into
a table named **Amazon DynamoDB `<table>`** with one row per item: `id` holds the
item's full key as JSON, and `document` holds the item in
[DynamoDB JSON](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/HowItWorks.NamingRulesDataTypes.html),
for example `{"total": {"N": "42"}}`. Binary values are base64 text.

Each sync scans the whole table, 100 items per request, and updates rows by `id`.
Records deleted at the
source stay in Lodge. A scan uses read capacity on the table
every time.

## 4. Add items

Use **Write to a connected app** with the record type **Item** and **Create**. The
record is the item in DynamoDB JSON and must include the full table key. Lodge adds
the item only if no item has the same key. It does not update or delete items.

If DynamoDB does not confirm a write, Lodge does not send it again. Check DynamoDB
before starting a new one.

## Troubleshooting

**"Cannot read the selected collection."**
The message includes the type of the underlying error. Check the region, the table
name and the permissions above.

**"Provide valid DynamoDB attribute values."**
Wrap each value in its type, for example `{"S": "text"}`.

References: [Scan](https://docs.aws.amazon.com/amazondynamodb/latest/APIReference/API_Scan.html).
