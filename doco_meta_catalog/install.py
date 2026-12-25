"""Catalog schema prerequisites, called only by native install/migrate hooks."""


_PERFORMANCE_INDEXES = (
    ("Meta Catalog Publication", ("state", "creation")),
    ("Meta Catalog Publication", ("state", "reason_code", "creation")),
    ("Meta Catalog Publication", ("state", "poll_complete", "polled_at", "creation")),
    ("Meta Catalog Publication Resolution", ("scope_revision", "prior_publication", "next_publication")),
    ("Meta CTWA Click", ("phone", "creation")),
)


def _ensure_performance_indexes():
    """Composite indexes backing the 5-minute publication sweep and CTWA lookup."""
    import frappe

    for doctype, fields in _PERFORMANCE_INDEXES:
        if not frappe.db.exists("DocType", doctype):
            continue
        try:
            frappe.db.add_index(doctype, list(fields))
        except Exception:
            frappe.log_error(
                title=f"doco_meta_catalog index skipped: {doctype}",
                message=frappe.get_traceback(),
            )


def ensure_catalog_schema():
    """Reuse Doco's unpublished-by-default gate without enabling the storefront."""
    import frappe

    field = frappe.get_meta("Item", cached=False).get_field("publish_on_web")
    if field and field.fieldtype != "Check":
        frappe.throw(
            "Item.publish_on_web must be Doco's canonical Check field. Review the schema before migrating."
        )
    if field and frappe.db.has_column("Item", "publish_on_web"):
        _ensure_performance_indexes()
        return

    frappe.get_attr("doco.patches.v0_0.add_publish_on_web_to_item.execute")()
    frappe.clear_cache(doctype="Item")
    field = frappe.get_meta("Item", cached=False).get_field("publish_on_web")
    if (
        not field
        or field.fieldtype != "Check"
        or not frappe.db.has_column("Item", "publish_on_web")
    ):
        frappe.throw(
            "Doco's Item.publish_on_web schema is incomplete. Synchronize Item through the guarded migration before using Meta Catalog."
        )
    _ensure_performance_indexes()
