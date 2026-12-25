"""Retention and payload pruning for Meta Catalog publication and diagnostic tables."""

from __future__ import annotations

import frappe
from frappe.utils import add_to_date, cint, now_datetime

DEFAULT_RETENTION_DAYS = 30
REQUEST_BODY_RETENTION_DAYS = 7
DELETE_BATCH = 500
TERMINAL_PUBLICATION_STATES = ("Processed", "Rejected", "Blocked")


def prune_processed_request_bodies(
    days: int | None = None, batch_size: int = DELETE_BATCH
) -> int:
    """Clear request_body JSON on Processed publications older than days in batches."""
    days = REQUEST_BODY_RETENTION_DAYS if days is None else cint(days)
    if days <= 0 or batch_size <= 0:
        return 0
    cutoff = add_to_date(now_datetime(), days=-days)
    cleared = 0
    while True:
        frappe.db.sql(
            """
            UPDATE `tabMeta Catalog Publication`
            SET request_body = NULL
            WHERE state = 'Processed'
              AND request_body IS NOT NULL
              AND request_body != ''
              AND creation < %s
            LIMIT %s
            """,
            (cutoff, batch_size),
        )
        updated = frappe.db._cursor.rowcount or 0
        frappe.db.commit()
        cleared += updated
        if updated < batch_size:
            break
    return cleared


def clear_old_publications(
    days: int | None = None, batch_size: int = DELETE_BATCH
) -> int:
    """Delete terminal Meta Catalog Publication rows and their child items in batches."""
    days = DEFAULT_RETENTION_DAYS if days is None else cint(days)
    if days <= 0 or batch_size <= 0:
        return 0
    cutoff = add_to_date(now_datetime(), days=-days)
    state_placeholders = ", ".join(["%s"] * len(TERMINAL_PUBLICATION_STATES))
    deleted = 0
    while True:
        rows = frappe.db.sql(
            f"""
            SELECT p.name
            FROM `tabMeta Catalog Publication` p
            WHERE p.state IN ({state_placeholders})
              AND p.creation < %s
              AND NOT EXISTS (
                  SELECT 1
                  FROM `tabMeta Catalog Publication Resolution` r
                  WHERE r.next_publication = p.name
              )
            LIMIT %s
            """,
            (*TERMINAL_PUBLICATION_STATES, cutoff, batch_size),
        )
        names = [row[0] for row in rows]
        if not names:
            break
        name_placeholders = ", ".join(["%s"] * len(names))
        frappe.db.sql(
            f"DELETE FROM `tabMeta Catalog Publication Item` WHERE parent IN ({name_placeholders})",
            tuple(names),
        )
        frappe.db.sql(
            f"DELETE FROM `tabMeta Catalog Publication` WHERE name IN ({name_placeholders})",
            tuple(names),
        )
        frappe.db.commit()
        deleted += len(names)
        if len(names) < batch_size:
            break
    return deleted


def _batched_delete(
    table: str,
    days: int | None,
    default_days: int = DEFAULT_RETENTION_DAYS,
    batch_size: int = DELETE_BATCH,
) -> int:
    """Delete rows older than days from table using the site-local clock."""
    days = default_days if days is None else cint(days)
    if days <= 0 or batch_size <= 0:
        return 0
    cutoff = add_to_date(now_datetime(), days=-days)
    deleted = 0
    while True:
        frappe.db.sql(
            f"DELETE FROM `{table}` WHERE creation < %s LIMIT %s",
            (cutoff, batch_size),
        )
        removed = frappe.db._cursor.rowcount or 0
        frappe.db.commit()
        deleted += removed
        if removed < batch_size:
            break
    return deleted


def clear_old_diagnostics(
    days: int | None = None, batch_size: int = DELETE_BATCH
) -> int:
    """Delete Meta Catalog Diagnostic rows older than days in batches."""
    return _batched_delete("tabMeta Catalog Diagnostic", days, batch_size=batch_size)


def clear_old_diagnostic_runs(
    days: int | None = None, batch_size: int = DELETE_BATCH
) -> int:
    """Delete Meta Catalog Diagnostic Run rows older than days in batches."""
    return _batched_delete(
        "tabMeta Catalog Diagnostic Run", days, batch_size=batch_size
    )


def _configured_days(doctype: str, default: int) -> int:
    """Return Log Settings window for doctype, or default when not yet registered."""
    value = frappe.db.get_value("Logs To Clear", {"ref_doctype": doctype}, "days")
    return default if value is None else cint(value)


def cleanup_old_records() -> dict[str, int]:
    """Daily retention job: clear old Processed payloads and prune expired Meta Catalog logs."""
    from doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic.meta_catalog_diagnostic import (
        MetaCatalogDiagnostic,
    )
    from doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic_run.meta_catalog_diagnostic_run import (
        MetaCatalogDiagnosticRun,
    )
    from doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_publication.meta_catalog_publication import (
        MetaCatalogPublication,
    )

    pub_days = _configured_days("Meta Catalog Publication", DEFAULT_RETENTION_DAYS)
    diag_days = _configured_days("Meta Catalog Diagnostic", DEFAULT_RETENTION_DAYS)
    run_days = _configured_days("Meta Catalog Diagnostic Run", DEFAULT_RETENTION_DAYS)
    return {
        "request_bodies_cleared": prune_processed_request_bodies(),
        "publications_deleted": MetaCatalogPublication.clear_old_logs(days=pub_days),
        "diagnostics_deleted": MetaCatalogDiagnostic.clear_old_logs(days=diag_days),
        "diagnostic_runs_deleted": MetaCatalogDiagnosticRun.clear_old_logs(
            days=run_days
        ),
    }
