# Multiple Ozon stores

Each connected store represents a separate activated Ozon Seller account with its own Client ID/API key. Creating accounts in Ozon remains an external registration process. `/stores` is restricted to administrators; staff can select an active store and operate its assigned catalog.

The legacy account remains `default` (Falaq Nashr, UZS), using the existing environment credentials and original state filenames. Unassigned books default to that account. Additional credentials and assignments live in `ozon-store-registry.json` in the private data directory, mode 0600. Include it in encrypted state backups; never publish it.

Each request carries a validated store ID. ContextVar routing selects account credentials and isolates Ozon cache, mappings, selections, pricing, publication reviews/history and FBS files. Background work, when explicitly enabled, iterates stores under the same application lock. Shared Uzum catalog and book drafts remain common. Accounts and login sessions remain common.

A book has one destination store. Existing publication history, existing-listing mappings and FBS mappings block silent reassignment. Currency changes clear the starting price before saving the new destination. Marketplace write adapters validate book/SKU assignments and use only the selected account credentials.

Connecting an account performs a read-only product-list request. Assigning books performs no marketplace writes. Existing live-stock verification and background-sync gates are preserved. Multiple Ozon accounts do not replace physical stock reconciliation or permit duplicating one quantity across stores.

Validation: 10 store-isolation/authorization/routing tests, existing regression suite, and real-browser tests with synthetic accounts and books. Browser checks include individual/bulk assignments, new-account connection, store-preserving navigation, staff access restrictions, secret redaction, and 320/768/1024/1440 px layouts. No live additional Ozon account or product listing was created during validation.
