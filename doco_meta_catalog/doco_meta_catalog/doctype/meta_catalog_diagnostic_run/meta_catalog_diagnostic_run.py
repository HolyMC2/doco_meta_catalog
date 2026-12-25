from frappe.model.document import Document


class MetaCatalogDiagnosticRun(Document):
    def validate(self):
        from doco_meta_catalog.publication import validate_evidence
        validate_evidence(self)

    def on_trash(self):
        import frappe
        frappe.throw("Publication evidence is retained.", frappe.PermissionError)

    @staticmethod
    def clear_old_logs(days: int = 30) -> int:
        """Frappe Log Settings interface for pruning expired diagnostic run headers."""
        from doco_meta_catalog.retention import clear_old_diagnostic_runs

        return clear_old_diagnostic_runs(days=days)
