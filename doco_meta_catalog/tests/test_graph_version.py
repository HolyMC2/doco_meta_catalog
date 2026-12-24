"""Bench-free: the catalog calls a live Graph API version, and a site with an old one saved moves up with its history."""

import contextlib
import importlib
import json
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

APP = Path(__file__).resolve().parents[1]
SETTINGS = "Meta Catalog Settings"
ACCOUNT = {"name": "Tienda", "phone_id": "222", "app_id": "333", "business_id": "444"}


class _Dict(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value


@contextlib.contextmanager
def app():
    """The app's modules imported fresh over a stand-in Frappe: import_module by the name inside the app."""
    frappe, requests = MagicMock(), ModuleType("requests")
    frappe._dict = _Dict
    frappe._ = lambda text: text
    frappe.whitelist = lambda *args, **kwargs: (lambda fn: fn)
    frappe.throw.side_effect = RuntimeError
    frappe.db.get_value.return_value = _Dict(ACCOUNT)
    requests.RequestException = type("RequestException", (Exception,), {})
    requests.request, requests.post = MagicMock(), MagicMock()
    document = ModuleType("frappe.model.document")
    document.Document = type("Document", (_Dict,), {})
    package = ModuleType("doco_meta_catalog")
    package.__path__ = [str(APP)]
    outbound = ModuleType("doco_meta_catalog.utils")
    outbound.assert_outbound_allowed = MagicMock()
    stand_ins = {
        "frappe": frappe,
        "frappe.utils": MagicMock(),
        "frappe.model": ModuleType("frappe.model"),
        "frappe.model.document": document,
        "requests": requests,
        "doco_meta_catalog": package,
        "doco_meta_catalog.utils": outbound,
        "doco_meta_catalog.sync": ModuleType("doco_meta_catalog.sync"),
    }
    with patch.dict(sys.modules):
        for name in [n for n in sys.modules if n.split(".")[0] == "doco_meta_catalog"]:
            del sys.modules[name]
        sys.modules.update(stand_ins)
        yield lambda name: importlib.import_module(f"doco_meta_catalog.{name}"), frappe, requests


def _settings(load, **values):
    module = load("doco_meta_catalog.doctype.meta_catalog_settings.meta_catalog_settings")
    doc = module.MetaCatalogSettings(catalog_id="111", whatsapp_account="Tienda", **values)
    doc.__dict__["get_token"] = lambda: "fictional-token"
    doc.__dict__["get_capi_token"] = lambda: "fictional-token"
    return doc


class TestPinnedVersion(unittest.TestCase):
    def test_the_default_has_at_least_90_days_left(self):
        with app() as (load, _, _):
            graph = load("graph_version")
        ends = graph.ENDS[graph.DEFAULT]
        self.assertGreaterEqual(
            ends - date.today(),
            timedelta(days=90),
            f"Meta stops answering {graph.DEFAULT} for the catalog around {ends}. Read the changelog linked in "
            "graph_version.py, correct ENDS with the date Meta gives, move DEFAULT and the settings' default "
            "to the newest version whose changes the catalog tolerates, and list the patch again.",
        )

    def test_the_settings_offer_the_same_default(self):
        with app() as (load, _, _):
            default = load("graph_version").DEFAULT
        folder = APP / "doco_meta_catalog" / "doctype" / "meta_catalog_settings"
        meta = json.loads((folder / "meta_catalog_settings.json").read_text())
        field = next(f for f in meta["fields"] if f["fieldname"] == "graph_api_version")
        self.assertEqual(field["default"], default)

    def test_no_other_module_pins_a_version(self):
        allowed = {"graph_version.py", "raise_ending_graph_version.py"}
        found = [
            str(path.relative_to(APP))
            for path in sorted(APP.rglob("*.py"))
            if path.name not in allowed
            and "tests" not in path.parts
            and re.search(r"""["'/]v\d{1,3}\.0\b""", path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(found, [])


class TestUrls(unittest.TestCase):
    ROOTS = (({}, "https://graph.facebook.com/v27.0"), ({"graph_api_version": "v28.0"}, "https://graph.facebook.com/v28.0"))

    def test_each_catalog_edge(self):
        edges = {
            ("POST", "items_batch"): "/111/items_batch",
            ("GET", "check_batch_request_status"): "/111/check_batch_request_status",
            ("GET", "products"): "/111/products",
            ("GET", "whatsapp_catalogs"): "/444/product_catalogs",
            ("GET", "whatsapp_phone"): "/222",
            ("GET", "whatsapp_commerce"): "/222/whatsapp_commerce_settings",
        }
        for saved, root in self.ROOTS:
            for (method, edge), path in edges.items():
                with self.subTest(edge, root=root), app() as (load, _, requests):
                    answer = MagicMock(status_code=200)
                    answer.iter_content.return_value = [b"{}"]
                    requests.request.return_value = answer
                    load("publication").graph_request(method, _settings(load, **saved), edge)
                    requests.request.assert_called_once()
                    self.assertEqual(requests.request.call_args.args, (method, root + path))

    def test_a_conversion(self):
        for saved, root in self.ROOTS:
            with self.subTest(root), app() as (load, frappe, requests):
                frappe.get_cached_doc.return_value = _settings(load, capi_dataset_id="555", **saved)
                requests.post.return_value = MagicMock(status_code=200)
                load("capi")._post({"event_name": "Lead"})
                self.assertEqual(requests.post.call_args.args, (root + "/555/events",))

    def test_a_product_set(self):
        for saved, root in self.ROOTS:
            for set_id, path in ((None, "/111/product_sets"), ("666", "/666")):
                with self.subTest(root, set_id=set_id), app() as (load, _, requests):
                    row = _Dict(name="S", set_name="S", dimension="brand", value="ACME", meta_set_id=set_id)
                    answer = MagicMock(status_code=200)
                    answer.json.return_value = {"id": "666"}
                    requests.post.return_value = answer
                    load("product_sets")._sync_one(row, _settings(load, **saved))
                    self.assertEqual(requests.post.call_args.args, (root + path,))


class TestSavedVersionMovesUp(unittest.TestCase):
    TODAY = date(2026, 12, 24)
    SCOPED = {
        "Meta Catalog Publication",
        "Meta Catalog Publication Resolution",
        "Meta Catalog Diagnostic Run",
        "Meta Catalog Diagnostic",
    }

    def _migrate(self, today=TODAY, **saved):
        """What the patch writes on a site whose settings hold `saved`: the version, and {doctype: (old, new)} revisions."""
        with app() as (load, frappe, _):
            frappe.db.get_singles_dict.return_value = _Dict(saved)
            module = load("patches.raise_ending_graph_version")
            with patch.object(module, "getdate", return_value=today):
                module.execute()
            version = [call.args for call in frappe.db.set_single_value.call_args_list]
            moved = {}
            for call in frappe.db.set_value.call_args_list:
                doctype, filters, field, value = call.args
                self.assertEqual((field, call.kwargs), ("scope_revision", {"update_modified": False}))
                moved[doctype] = (filters["scope_revision"], value)
            return version, moved

    def test_only_an_ended_or_ending_version_moves(self):
        cases = {
            "v17.0": "v27.0",
            "v21.0": "v27.0",
            "v24.0": "v27.0",
            "v25.0": "v27.0",
            "v26.0": "v26.0",
            "v27.0": "v27.0",
            "v30.0": "v30.0",
        }
        for saved, kept in cases.items():
            with self.subTest(saved):
                version, moved = self._migrate(catalog_id="111", graph_api_version=saved)
                self.assertEqual(version, [] if saved == kept else [(SETTINGS, "graph_api_version", kept)])
                self.assertEqual(set(moved), set() if saved == kept else self.SCOPED)

    def test_what_was_published_stays_under_the_same_catalog(self):
        with app() as (load, _, _):
            scope = load("publication").scope
            old = _Dict(catalog_id="111", whatsapp_account="Tienda", graph_api_version="v21.0")
            before = scope(old)["scope_revision"]
            after = scope(_Dict(old, graph_api_version="v27.0"))["scope_revision"]
        self.assertNotEqual(before, after)
        for saved in ({"graph_api_version": "v21.0"}, {}):
            with self.subTest(saved):
                _, moved = self._migrate(catalog_id="111", whatsapp_account="Tienda", **saved)
                self.assertEqual(moved, dict.fromkeys(self.SCOPED, (before, after)))

    def test_a_site_without_a_catalog(self):
        self.assertEqual(self._migrate(), ([], {}))
        version, moved = self._migrate(graph_api_version="v21.0")
        self.assertEqual((version, moved), ([(SETTINGS, "graph_api_version", "v27.0")], {}))

    def test_a_site_that_migrates_months_later_uses_that_day(self):
        version, _ = self._migrate(today=date(2027, 4, 1), catalog_id="111", graph_api_version="v26.0")
        self.assertEqual(version, [(SETTINGS, "graph_api_version", "v27.0")])


if __name__ == "__main__":
    unittest.main()
