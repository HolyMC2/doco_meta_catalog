# Changelog

Newest entry first. An entry says what changed and why, the lane, and any migration or rollback step.

## 2026-12-13 — cached settings on stock/invoice/lead hooks, idle 5-min cron fast-exit, and composite indexes (lane `perf-connectors-crons-and-boot`)

**Why.** `sync._get_settings()` called uncached `frappe.get_doc("Meta Catalog Settings")` on every `Item`, `Item Price`, `Bin`, `Stock Ledger Entry`, and `Sales Order` hook; `capi._enabled()` and `capi.on_sales_invoice_submit()` called uncached `frappe.db.get_single_value` on every `Sales Invoice` submit and `CRM Lead` insert; `publication.process_pending` ran three unindexed table scans on `tabMeta Catalog Publication` every 5 minutes even on unconfigured sites.

**Change.**
- `sync._get_settings()`: switched from `frappe.get_doc` to `frappe.get_cached_doc`.
- `capi._enabled()` and `capi.on_sales_invoice_submit()`: read `Meta Catalog Settings` via `frappe.get_cached_doc` instead of uncached `frappe.db.get_single_value`.
- `publication.process_pending_job()` (wired in `hooks.py` `*/5`): O(1) fast-exit via cached `Meta Catalog Settings` when both `enabled` and `catalog_id` are unset, while still settling in-flight publications on sites with a configured `catalog_id`.
- `install._ensure_performance_indexes()`: idempotent composite indexes on `Meta Catalog Publication`, `Meta Catalog Publication Resolution`, and `Meta CTWA Click` during `ensure_catalog_schema` (`after_install`/`after_migrate`).

**Tests.** Updated `doco_meta_catalog/tests/test_stock_hook_isolation.py` to assert `get_cached_doc` (and zero uncached `get_doc` calls) and added `doco_meta_catalog/tests/test_perf_crons.py` (5 bench-free tests).

**Migration and rollback.** Indexes are added idempotently on `bench migrate`; rollback by reverting the commit.
