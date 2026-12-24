# Changelog

Newest entry first. An entry says what changed and why, the lane, and any migration or rollback step.

## 2026-12-24 — the catalog speaks a Graph API version Meta still answers, and saved old ones move up (lane `graph-vigente`, with doco_marketing, doco and crm)

**Why.** The default was v21.0. The Graph API ends it on 2027-01-21, and the catalog's own edges (`items_batch`, `products`, `product_sets`) are Marketing API, which retires a version about a year after its release: v24.0 ended on 2026-11-10 and v25.0 ends on 2027-02-23. Past its end Meta refuses a call or upgrades it by itself, which it does only while the next version changes nothing on that edge.

**Change.**
- `graph_version.py`: the default, v27.0, in one place, with the end dates and their source. `publication.scope`, `Meta Catalog Settings` and its field default read it. v22.0 to v27.0 change nothing the catalog uses: v24.0 limits a batch to 30 MB (ours stop at 8) and v27.0 retires `/batch`, not `/items_batch`.
- Meta has not dated the end of v26.0 nor v27.0. The table counts a year from their release, as the earlier ones lasted.

**Migration.** Patch `raise_ending_graph_version`: a saved version that ended, or ends within 180 days, moves to v27.0; it never lowers one. The version is part of the binding's identity (`scope_revision`), so the patch carries the publications, resolutions, runs and diagnostics of the current catalog to the new one. Without that, batches in flight would block and products taken out of the shop would stay on Meta. `scope_json` keeps the version each batch really used.

**Tests.** Bench-free `tests/test_graph_version.py`: the address of every call, the patch, and a check that goes red when the default has under 90 days left; the `tests` workflow runs it on every land. On a site, `test_publication_sql`.

**Settings and rollback.** Nothing to switch on. Revert the code; the raised version may stay, the old code reads it from the settings.

## 2026-12-13 — cached settings on stock/invoice/lead hooks, idle 5-min cron fast-exit, and composite indexes (lane `perf-connectors-crons-and-boot`)

**Why.** `sync._get_settings()` called uncached `frappe.get_doc("Meta Catalog Settings")` on every `Item`, `Item Price`, `Bin`, `Stock Ledger Entry`, and `Sales Order` hook; `capi._enabled()` and `capi.on_sales_invoice_submit()` called uncached `frappe.db.get_single_value` on every `Sales Invoice` submit and `CRM Lead` insert; `publication.process_pending` ran three unindexed table scans on `tabMeta Catalog Publication` every 5 minutes even on unconfigured sites.

**Change.**
- `sync._get_settings()`: switched from `frappe.get_doc` to `frappe.get_cached_doc`.
- `capi._enabled()` and `capi.on_sales_invoice_submit()`: read `Meta Catalog Settings` via `frappe.get_cached_doc` instead of uncached `frappe.db.get_single_value`.
- `publication.process_pending_job()` (wired in `hooks.py` `*/5`): O(1) fast-exit via cached `Meta Catalog Settings` when both `enabled` and `catalog_id` are unset, while still settling in-flight publications on sites with a configured `catalog_id`.
- `install._ensure_performance_indexes()`: idempotent composite indexes on `Meta Catalog Publication`, `Meta Catalog Publication Resolution`, and `Meta CTWA Click` during `ensure_catalog_schema` (`after_install`/`after_migrate`).

**Tests.** Updated `doco_meta_catalog/tests/test_stock_hook_isolation.py` to assert `get_cached_doc` (and zero uncached `get_doc` calls) and added `doco_meta_catalog/tests/test_perf_crons.py` (5 bench-free tests).

**Migration and rollback.** Indexes are added idempotently on `bench migrate`; rollback by reverting the commit.
