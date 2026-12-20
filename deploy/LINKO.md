# Linko warehouse integration

Only `Основной Ташкент`, warehouse ID `1`, is authorized.

## Verified dashboard contract

- GET `https://falaq.linko.uz/ru/api/v1/stock/all_balances/?in_way=true&page=1&page_size=25&stock=1&show_in=amount`
- Authentication: `Authorization: Token <LINKO_API_TOKEN>`, stored privately in the environment file. Never expose through public state or logs.
- Response: `count`, `next`, `previous`, `results`.
- Product: `id`, `title`, `barcode`, `vendor_code`, `measurement.name`, decimal strings `available`, `balance`, `reserved`.
- Use `available` directly in units `шт`. Do not subtract reservations a second time, multiply by box quantity, or add in-transit stock.
- Validate full pagination, exact origin/path/warehouse, counts and unique IDs before accepting a snapshot. Failed/incomplete fetches never become zero-stock writes.
- This is the dashboard API, not a documented public support contract. Token expiry/renewal is not verified. Authentication failures preserve the previous snapshot, expose a failure status, and prevent stock writes.

## Mapping and publishing


Admin users map each SKU on `/linko`. Each Linko product can be assigned once, preventing duplication of one physical balance across multiple listings. Multiple distinct SKUs must have distinct confirmed source mappings; title similarity alone never writes stock. If several Uzum SKUs intentionally share one physical Linko product, a separate allocation policy is required before they can all be published.

The worker runs under the existing workspace/request locks and checks every 30 seconds whether the two-hour interval is due. It refreshes Linko and writes only mapped, eligible, FBS-linked SKUs using their verified shop credential. The legacy shared-stock writer is mutually exclusive. Existing Uzum-to-Ozon/WB mirroring remains separate and reads Uzum.

Writes record durable intent before sending. Readback confirms the result. Uncertain writes remain pending rather than retrying blindly; mappings cannot be changed while pending. Operational reconciliation is required if a pending write cannot be confirmed.

## Cost and inventory import — 2026-12-12

Verified against the Linko dashboard bundle and live warehouse response: add `with_price=true` to the all-balances request. `net_cost` is the unit себестоимость; `price` is the total cost of available stock, not a selling price or unit cost. Preserve decimal strings; absent costs stay null and display as unspecified, not zero. Values are in Linko's primary currency, without conversion.

The importer also retains `defects` and `given` (in transit), separately from `balance` (usable on-hand), `reserved`, and `available`. Only `available` remains eligible for the existing stock writer. The inventory table appears before SKU mapping, supports title/article/barcode search, and imports every Linko product independently of marketplace mappings. Existing scheduled refresh includes costs every two hours when enabled. This change does not create SKU mappings or change marketplace sale prices.

## Uzum purchase-cost write capability (verified 2026-12-12)

Current official OpenAPI (`https://api-seller.uzum.uz/api/seller-openapi/swagger/api-docs`) exposes purchasePrice for reading, but NewPriceSku for POST /v1/product/{shopId}/sendPriceData only includes fullPrice, sellPrice, skuId, skuTitle. There is no documented purchase-cost writer. Do not send Linko costs as selling prices or silently add unsupported purchasePrice fields to this request.

Uzum's official supply manual (https://seller.uzum.uz/manual/6.product-preparation/) says себестоимость is entered when preparing a supply and cannot be changed after the supply is created. No direct cost-send button or live cost write was implemented. A future supply-preparation/export flow needs its own confirmed scope.

## Local SKU costs (2026-12-14)

`product_costs.py` persists separate cost mappings and an observed-change history in `product-costs.json`. Cost mappings do not populate the stock writer's mappings. Multiple SKUs may deliberately share one cost source without duplicating stock. Admin-only `POST /api/linko/costs` accepts optimistic revision, currency, and per-SKU changes (`linkoId`, null to exclude, or `auto` to resume discovery).

The existing server worker refreshes Linko every two hours even when stock transfer is disabled. Each complete source snapshot reconciles the current catalog, including newly added Linko products. Automatic matching uses exact identifiers, normalized unambiguous title inclusion, and explicit numbered volumes. Ambiguous editions, colour-coded variants, bundles and spelling differences require review on `/linko`. Missing costs remain null; zero is a valid cost. Prior costs remain visible with a stale flag on source failures; stale costs are excluded from calculations. The source is always warehouse 1, Основной Ташкент.

Linko's balances response does not declare currency. The administrator must select the account's actual primary currency. The application only compares Linko UZS with Uzum UZS; it does not infer an exchange rate or treat another currency as som.

Catalog SKU details expose the current Linko cost and provenance. Uzum sales aggregation now retains exact `skuTitle` (the finance API does not return `skuId`) so variants are not mixed. Older product-only aggregates are costed only for single-SKU products. Refresh the Uzum report to rebuild variant-level aggregates. Reports show **current-cost estimates**, covered/missing units, and matched revenue less estimated cost **before marketplace fees, logistics, taxes and returns**, never label this as net profit. Recorded cost history is not retroactively applied to older sales.

