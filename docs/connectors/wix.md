# Wix Stores connector

The Wix Stores connector reads orders, products, inventory, collections and coupons
from one Wix site. It can also create and update products, inventory, fulfillments
and coupons.

It uses Wix Stores Catalog V1 for products, inventory and collections. Wix says each
site supports [either Catalog V1 or Catalog V3](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v3/introduction),
so these do not work on a Catalog V3 site.

## 1. Create an API key

1. As the Wix account owner or a co-owner, open
   [API Keys](https://manage.wix.com/account/api-keys) and generate a key.
2. Give the key read permission for Wix Stores and Wix eCommerce. Add manage
   permissions for what Lodge will change. Reading coupons needs **Manage Coupons**.
3. Copy the site ID. Open the site's dashboard and take the ID that follows
   `/dashboard/` in the address.

## 2. Add the connector

In Lodge, choose **Add connector** and select **Wix Stores**.

| Field | Required | Notes |
|---|---:|---|
| Wix Site ID | Yes | The ID from step 1, in UUID form. |
| Record types | No | Orders, order items, products and inventory are on by default. Collections and coupons are optional. |
| Wix API Key | Yes | The key from step 1. |

Then choose who may use the connection, review, and connect. See
[account access](account-access.md).

## 3. Sync behavior

Add the connection to a pipeline and run it manually or on a schedule. Each record type goes
into its own table, such as **Wix Stores Orders** and **Wix Stores Order Items**.
Orders, order items and products have flat columns for common values such as totals,
buyer, SKU and price. Orders and products also keep the full Wix record in `raw`.

Each sync reads everything again and updates rows by `id`. Records deleted at the
source stay in Lodge.
A sync reads 100 records per page and at most 200 pages per record type, then
fails if there are more.

## 4. Write to Wix

Use **Write to a connected app**. The connection can only read until you allow
specific write actions.

| Record type | Operations | Notes |
|---|---|---|
| Store product | Create, update | Creating needs `name` and `price`. A new product is hidden unless `visible` is true. |
| Product inventory | Update | Needs the inventory item `id` and `trackQuantity`. |
| Order fulfillment | Create, update | Creating needs `order_id`. Without `lineItems`, Lodge fulfills every line item on the order. Updating changes tracking and also needs `fulfillment_id`. |
| Discount coupon | Create, update, delete | Creating needs `name`, `code` and exactly one of `percentOffRate`, `moneyOffAmount` or `freeShipping`. |

- **Inventory**: `trackQuantity` is required, because Wix stops tracking stock for the
  whole product when it is missing. For a product without variants, send `quantity`
  or `inStock`. For one with variants, send `variants`: a list with each `variantId`
  and its `quantity` or `inStock`.
- **Fulfillment**: when you send tracking, Wix needs both `trackingNumber` and
  `shippingProvider`. Wix may email the buyer, depending on the site's settings.
- **Coupon times**: `startTime` and `expirationTime` take a time with a time zone, for
  example `2027-01-31T23:59:59Z`, or milliseconds since 1970. A coupon starts now
  unless you send `startTime`.
- **Coupon minimum**: a coupon with `minimumSubtotal` applies to the whole order.
  Without one, it applies to all store products.
- **Products**: an update can include the `lastUpdated` value you reviewed. Lodge then
  refuses the change if the product changed since.

If Wix does not confirm a write, Lodge does not send it again. Check Wix
before starting a new one.

## Troubleshooting

**The connection check fails.**
The check reads one product. Check the site ID, the key's permissions, and that the
site uses Catalog V1.

References: [Wix API keys](https://dev.wix.com/docs/api-reference/articles/authentication/api-keys/about-api-keys),
[inventory updates](https://dev.wix.com/docs/api-reference/business-solutions/stores/catalog-v1/inventory/update-inventory-variants),
[create a fulfillment](https://dev.wix.com/docs/api-reference/business-solutions/e-commerce/orders/order-fulfillments/create-fulfillment).
