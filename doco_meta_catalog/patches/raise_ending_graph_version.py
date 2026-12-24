"""A saved Graph API version that Meta stopped answering, or stops within six months, moves to the current one and keeps the catalog's history."""

import frappe
from frappe.utils import getdate

from doco_meta_catalog import graph_version, publication

SETTINGS = "Meta Catalog Settings"
SCOPED = (publication.DOCTYPE, publication.RESOLUTION, publication.RUN, "Meta Catalog Diagnostic")


def execute():
    # Locked first: a batch on its way to Meta holds these rows until it has written its answer.
    settings = frappe.db.get_singles_dict(SETTINGS, for_update=True)
    if not settings.get("graph_api_version") and not settings.get("catalog_id"):
        return
    # A catalog with no version saved spoke the default of that time.
    spoken = settings.get("graph_api_version") or "v21.0"
    version = graph_version.current(spoken, getdate())
    if version == spoken:
        return
    before, after = _revision(settings, spoken), _revision(settings, version)
    frappe.db.set_single_value(SETTINGS, "graph_api_version", version)
    if not before:
        return
    # The version is part of the binding's identity. Without this, what was already published would
    # read as another catalog's: batches in flight would block and retired products would stay on Meta.
    for doctype in SCOPED:
        frappe.db.set_value(
            doctype, {"scope_revision": before}, "scope_revision", after, update_modified=False
        )


def _revision(settings, version):
    try:
        return publication.scope(frappe._dict(settings, graph_api_version=version))["scope_revision"]
    except ValueError:
        # No usable catalog or account: nothing could be published under this binding.
        return None
