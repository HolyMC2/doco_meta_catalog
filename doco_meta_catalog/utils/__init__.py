import frappe


def assert_outbound_allowed():
    """Refuse ANY outbound Meta write when the site opts in via site_config ``meta_catalog_block_outbound``."""
    if frappe.conf.get("meta_catalog_block_outbound"):
        # Mirror and test sites only: tells support why nothing reached Meta.
        frappe.throw(  # jargon-ok
            "Meta Catalog: outbound Meta writes are blocked on this site "
            "(site_config meta_catalog_block_outbound). This is a mirror/lab "
            "guard — the settings here point at the LIVE catalog."
        )
