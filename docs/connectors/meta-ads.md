# Meta Ads connector

The Meta Ads connector reads campaigns, ad sets, ads and daily performance for one ad
account. It can also create and update them.

## 1. Get a system user token

1. Open [system users in Meta Business Settings](https://business.facebook.com/settings/system-users).
2. Create or select a system user and assign the ad account to it.
3. Generate a token with `ads_read`. Add `ads_management` if Lodge will make
   changes.
4. Copy the ad account ID from Ads Manager or Business Settings.

A token can be [issued to expire after 60 days](https://developers.facebook.com/docs/business-management-apis/system-users/install-apps-and-generate-tokens).
Lodge does not refresh it. Replace an expiring token before then.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Meta Ads**.

| Field | Required | Notes |
|---|---:|---|
| Ad Account ID | Yes | `act_123456789` or the number alone. |
| Record types | No | Campaigns, ad sets, ads and daily insights. All four are on by default. |
| Daily insights lookback (days) | No | 1 to 365. Defaults to 30. |
| System User Access Token | Yes | The token from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Each record type goes
into its own table: **Meta Ads Campaigns**, **Meta Ads Ad Sets**, **Meta Ads Ads** and
**Meta Ads Daily Insights**.

Each sync reads everything again and updates rows by `id`. Records deleted at the
source stay in Lodge.

Daily insights have one row per ad per day, for the lookback period ending today. The
row `id` is the ad ID and the date. Besides Meta's own fields, Lodge adds purchases,
purchase value, adds to cart, checkouts started and return on ad spend, taken from the
actions Meta reports. Days older than the lookback keep their last synced values.

A sync reads 100 records per page and at most 200 pages per record type, then fails
if there are more. A shorter lookback reduces the number of insight rows.

## 4. Write to Meta Ads

Use **Write to a connected app**. The connection can only read until you allow
specific write actions.

| Record type | Operations | Required to create |
|---|---|---|
| Campaign | Create, update | `name`, `objective` |
| Ad set | Create, update | `name`, `campaign_id`, `optimization_goal`, `billing_event`, `targeting` |
| Ad | Create, update | `name`, `adset_id`, `creative_id` |
| Ad creative | Create | `name`, and `object_story_id` or `object_story_spec` |

- New campaigns, ad sets and ads are paused unless you set `status` to `ACTIVE`.
- Budgets and bids are whole numbers in the smallest currency unit, such as cents.
- `objective` is one of Meta's `OUTCOME_` objectives, such as `OUTCOME_SALES`.
- An update can include the `updated_time` you reviewed. Lodge then refuses the change
  if the record changed since.

If Meta does not confirm a write, Lodge does not send it again. Check Meta
before starting a new one.

## Troubleshooting

**The connection check fails.**
Check that the system user is assigned to the ad account and the token has `ads_read`.

**"Meta Ads exceeded 200 pages."**
Lower the insights lookback, or turn off record types you do not need.

References: [Marketing API](https://developers.facebook.com/docs/marketing-apis/).
