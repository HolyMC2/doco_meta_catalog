"""Bench-free tests for cached settings reads, idle cron fast-exits, and composite indexes."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

APP_ROOT = Path(__file__).parents[1]


def _load_module(alias: str, filename: str, modules: dict):
    spec = importlib.util.spec_from_file_location(alias, APP_ROOT / filename)
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(mod)
    return mod


class _Settings(dict):
    def __getattr__(self, key):
        return self.get(key)


class TestPerfCronsAndCaching(unittest.TestCase):
    def _base_imports(self):
        api = MagicMock()
        api.whitelist.return_value = lambda fn: fn
        utils = ModuleType("frappe.utils")
        utils.cint = lambda v=0: int(float(v or 0))
        utils.flt = lambda v=0: float(v or 0)
        utils.get_datetime = lambda v=None: v
        utils.now_datetime = MagicMock()
        utils.get_url = MagicMock()
        utils.strip_html_tags = MagicMock()
        utils.today = MagicMock()
        pkg = ModuleType("doco_meta_catalog")
        pkg.__path__ = [str(APP_ROOT)]
        outbound = ModuleType("doco_meta_catalog.utils")
        outbound.assert_outbound_allowed = MagicMock()
        contract = ModuleType("doco_meta_catalog.publication_contract")
        requests_mod = ModuleType("requests")
        requests_mod.RequestException = Exception
        return api, {
            "frappe": api,
            "frappe.utils": utils,
            "requests": requests_mod,
            "doco_meta_catalog": pkg,
            "doco_meta_catalog.utils": outbound,
            "doco_meta_catalog.publication_contract": contract,
        }

    def test_hooks_wires_process_pending_job(self):
        hooks = _load_module("perf_hooks", "hooks.py", {})
        self.assertEqual(
            hooks.scheduler_events["cron"]["*/5 * * * *"],
            ["doco_meta_catalog.publication.process_pending_job"],
        )

    def test_process_pending_job_skips_when_unconfigured(self):
        api, mods = self._base_imports()
        api.get_cached_doc.return_value = _Settings(enabled=0, catalog_id="")
        pub = _load_module("perf_pub_skip", "publication.py", mods)
        with patch.object(pub, "process_pending") as inner:
            pub.process_pending_job()
        inner.assert_not_called()
        api.get_all.assert_not_called()

    def test_process_pending_job_runs_when_catalog_wired_even_if_disabled(self):
        api, mods = self._base_imports()
        api.get_cached_doc.return_value = _Settings(enabled=0, catalog_id="987654")
        pub = _load_module("perf_pub_run", "publication.py", mods)
        with patch.object(pub, "process_pending") as inner:
            pub.process_pending_job()
        inner.assert_called_once()

    def test_capi_enabled_and_purchase_source_use_cached_settings(self):
        api, mods = self._base_imports()
        api.get_cached_doc.return_value = _Settings(capi_enabled=0, capi_purchase_source="website")
        capi = _load_module("perf_capi", "capi.py", mods)
        self.assertFalse(capi._enabled())
        api.db.get_single_value.assert_not_called()

        api.get_cached_doc.return_value = _Settings(capi_enabled=1, capi_purchase_source="physical_store")
        doc = _Settings(
            name="SI-1", is_return=0, grand_total=150, customer=None,
            contact_email="buyer@example.com", contact_mobile="", currency="MXN",
            company="Test Co", items=[SimpleNamespace(item_code="ITEM-1")],
        )
        with patch.object(capi, "emit") as emit:
            capi.on_sales_invoice_submit(doc)
        api.db.get_single_value.assert_not_called()
        emit.assert_called_once()
        self.assertEqual(emit.call_args.kwargs["action_source"], "physical_store")

    def test_install_ensures_performance_indexes(self):
        api, mods = self._base_imports()
        added = []
        api.db.exists.return_value = True
        api.db.add_index.side_effect = lambda dt, fields: added.append((dt, tuple(fields)))
        inst = _load_module("perf_install", "install.py", mods)
        with patch.dict(sys.modules, {"frappe": api}):
            inst._ensure_performance_indexes()
        self.assertIn(("Meta Catalog Publication", ("state", "reason_code", "creation")), added)
        self.assertIn(("Meta Catalog Publication", ("state", "poll_complete", "polled_at", "creation")), added)
        self.assertIn(("Meta CTWA Click", ("phone", "creation")), added)


if __name__ == "__main__":
    unittest.main()
