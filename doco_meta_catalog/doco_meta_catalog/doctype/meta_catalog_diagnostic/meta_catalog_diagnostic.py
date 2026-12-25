from frappe.model.document import Document


class MetaCatalogDiagnostic(Document):
    def validate(self):
        from doco_meta_catalog.publication import validate_evidence
        validate_evidence(self)

    def on_trash(self):
        import frappe
        frappe.throw("Catalog diagnostic history is retained.", frappe.PermissionError)

    @staticmethod
    def clear_old_logs(days: int = 30) -> int:
        """Frappe Log Settings interface for pruning expired item diagnostic rows."""
        from doco_meta_catalog.retention import clear_old_diagnostics

        return clear_old_diagnostics(days=days)
