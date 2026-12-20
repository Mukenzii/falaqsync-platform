# Seller dashboards — December 3, 2026

Three separate authenticated pages: `/sales/uzum`, `/sales/ozon`, `/sales/wb`, linked through “Sotuvlar”. Daily (today), weekly (Monday through today), monthly (month-to-date), and custom date views use Tashkent dates. Custom dates are limited to the rolling last 90 days. Revenue and item graphs support daily/weekly/monthly grouping, with an equivalent accessible table. Dates filter sales KPIs and top books; stock always shows the latest snapshot. Prices are hidden from catalog cards and expanded SKU details only; publishing and price calculations remain intact.

Read-only data sources:
- Uzum `/v1/finance/orders`, ungrouped, complete `totalElements` pagination, configured catalog shops grouped by authorized API key. Issued items count as sales; unissued processing/cancelled orders do not. Revenue is gross seller unit price × issued quantity, before returns and fees. Cancellation quantities are separate from actual return quantities.
- Ozon current `/v4/posting/fbs/list` and `/v3/posting/fbo/list`, cursor pagination, plus `/v1/returns/list`. Delivered items count as sales, gross product prices as revenue. Orders are deduplicated across postings. Orders use creation-date cohorts; returns use return dates and are not deducted from gross revenue.
- WB Statistics `/api/v1/supplier/orders` and `/api/v1/supplier/sales`. Sales (`S`) and returns (`R`) are separate events. Gross buyer-paid `finishedPrice` is in seller RUB; it is not payout/profit. Statistics fields may lag by 24 hours. Reports require the Statistics token category.

Fresh stock is read from Uzum FBS, Ozon `/v4/product/info/stocks` (FBS only), and WB seller-warehouse stock by `chrtId`. Unknown WB quantities stay unknown. No dashboard operation writes marketplace products, prices, orders, or inventory.

The background report jobs preserve HTTP responsiveness. Report refreshes coalesce per account. Auto refresh on opening is limited to hourly (Uzum/Ozon); manual refresh to 15 minutes. WB is limited to three hours to accommodate base-token report limits; multipage reports stop with an explicit incomplete-data error if the provider denies further requests. Last cached results survive restarts. Only date/product aggregates and private SHA-256 order membership tokens for accurate distinct-order counts are persisted; tokens never appear in the dashboard API. Legacy empty caches remain usable during WB’s existing cooldown; nonempty caches need a schema refresh.  customer details and raw order records are not stored in dashboard files. API failure renders unknown, not zero. Currency totals are never combined.

## Ozon total_items migration

Official notice: https://dev.ozon.ru/news/801-Otkaz-ot-polia-total-v-metodakh-Seller-API/
On December 7, 2026 Ozon removes `total` from `/v3/product/list`, `/v4/product/info/stocks`, and `/v5/product/info/prices`. All count-aware callers now prefer validated `total_items`. Legacy `total` is accepted only when the new key is absent; a malformed new value never silently falls back. Internal cache/UI `total` aliases remain for compatibility and do not depend on the remote legacy field.

Official references:
- https://dev.ozon.ru/news/734-Otkliuchenie-starykh-metodov-Seller-API-dlia-raboty-s-postingami/
- https://dev.wildberries.ru/en/docs/openapi/reports
- Local official Uzum OpenAPI schema: `../../work/uzum-openapi.json`, served by api-seller.uzum.uz.

UI contract: match the existing navy/blue brand, use separate marketplace tabs, explicit date scope and freshness, six readable metrics, daily chart with equivalent table, ranked books, searchable current stock. Support loading, empty, unavailable and partial data; retain keyboard-operable controls and responsive tables. No copied seller branding or proprietary dashboard layouts.
