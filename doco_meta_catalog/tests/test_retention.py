"""Bench-free unit tests for Meta Catalog retention and payload pruning."""

from __future__ import annotations

import ast
import datetime
import importlib.util
import sys
import unittest
from pathlib import Path
from types import ModuleType
from typing import Protocol, runtime_checkable
from unittest.mock import MagicMock, patch

APP_ROOT = Path(__file__).parents[1]
FIXED_NOW = datetime.datetime(2026, 9, 13, 17, 42, 13)


def _add_to_date(value, days=0, hours=0, **_kw):
    return value + datetime.timedelta(days=days, hours=hours)


def _load_module(alias: str, relpath: str, modules: dict):
    spec = importlib.util.spec_from_file_location(alias, APP_ROOT / relpath)
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(mod)
    return mod


def _base_modules():
    api = MagicMock()
    utils = ModuleType("frappe.utils")
    utils.cint = lambda v=0: int(float(v or 0))
    utils.now_datetime = MagicMock(return_value=FIXED_NOW)
    utils.add_to_date = MagicMock(side_effect=_add_to_date)
    model_mod = ModuleType("frappe.model")
    doc_mod = ModuleType("frappe.model.document")

    class _Document:
        pass

    doc_mod.Document = _Document
    return api, {
        "frappe": api,
        "frappe.utils": utils,
        "frappe.model": model_mod,
        "frappe.model.document": doc_mod,
    }


def _sql_literals(source: str) -> list[str]:
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                docstrings.add(id(body[0].value))
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


class _FakeDb:
    def __init__(self, rowcounts=None, select_batches=None, config_days=None):
        self.calls: list[tuple[str, tuple | None]] = []
        self.commits = 0
        self._rowcounts = list(rowcounts or [0])
        self._select_batches = list(select_batches or [])
        self._config_days = dict(config_days or {})
        self._cursor = MagicMock()
        self._cursor.rowcount = 0

    def sql(self, query: str, values=None):
        self.calls.append((query, values))
        if query.lstrip().upper().startswith("SELECT"):
            return self._select_batches.pop(0) if self._select_batches else []
        self._cursor.rowcount = self._rowcounts.pop(0) if self._rowcounts else 0
        return []

    def commit(self):
        self.commits += 1

    def get_value(self, doctype, filters, fieldname):
        if doctype == "Logs To Clear" and isinstance(filters, dict):
            return self._config_days.get(filters.get("ref_doctype"))
        return None


class TestRetention(unittest.TestCase):
    def _load_retention(self, db=None):
        api, mods = _base_modules()
        if db is not None:
            api.db = db
        ret = _load_module("test_ret_mod", "retention.py", mods)
        return ret, api, mods

    def test_prune_processed_request_bodies_batches_and_commits(self):
        db = _FakeDb(rowcounts=[2, 2, 1])
        ret, _, _ = self._load_retention(db)

        cleared = ret.prune_processed_request_bodies(days=7, batch_size=2)

        self.assertEqual(cleared, 5)
        self.assertEqual(db.commits, 3)
        self.assertEqual(len(db.calls), 3)
        expected_cutoff = FIXED_NOW - datetime.timedelta(days=7)
        for sql, params in db.calls:
            self.assertIn("SET request_body = NULL", sql)
            self.assertIn("state = 'Processed'", sql)
            self.assertIn("request_body IS NOT NULL", sql)
            self.assertEqual(params, (expected_cutoff, 2))

    def test_prune_processed_request_bodies_zero_days_is_noop(self):
        db = _FakeDb(rowcounts=[5])
        ret, _, _ = self._load_retention(db)

        self.assertEqual(ret.prune_processed_request_bodies(days=0), 0)
        self.assertEqual(db.calls, [])
        self.assertEqual(db.commits, 0)

    def test_clear_old_publications_deletes_children_before_parents_in_batches(self):
        db = _FakeDb(
            select_batches=[
                [("PUB-1",), ("PUB-2",)],
                [("PUB-3",)],
            ]
        )
        ret, _, _ = self._load_retention(db)

        deleted = ret.clear_old_publications(days=30, batch_size=2)

        self.assertEqual(deleted, 3)
        self.assertEqual(db.commits, 2)
        self.assertEqual(len(db.calls), 6)

        # First batch: select -> delete children -> delete parents
        select_sql, select_params = db.calls[0]
        self.assertIn("tabMeta Catalog Publication", select_sql)
        self.assertIn("tabMeta Catalog Publication Resolution", select_sql)
        self.assertEqual(
            select_params,
            ("Processed", "Rejected", "Blocked", FIXED_NOW - datetime.timedelta(days=30), 2),
        )
        self.assertIn("DELETE FROM `tabMeta Catalog Publication Item`", db.calls[1][0])
        self.assertEqual(db.calls[1][1], ("PUB-1", "PUB-2"))
        self.assertIn("DELETE FROM `tabMeta Catalog Publication`", db.calls[2][0])
        self.assertEqual(db.calls[2][1], ("PUB-1", "PUB-2"))

        # Second batch: short batch terminates loop
        self.assertIn("DELETE FROM `tabMeta Catalog Publication Item`", db.calls[4][0])
        self.assertEqual(db.calls[4][1], ("PUB-3",))
        self.assertIn("DELETE FROM `tabMeta Catalog Publication`", db.calls[5][0])
        self.assertEqual(db.calls[5][1], ("PUB-3",))

    def test_clear_old_publications_zero_days_is_noop(self):
        db = _FakeDb(select_batches=[[("PUB-1",)]])
        ret, _, _ = self._load_retention(db)

        self.assertEqual(ret.clear_old_publications(days=0), 0)
        self.assertEqual(db.calls, [])
        self.assertEqual(db.commits, 0)

    def test_clear_old_diagnostics_and_runs_batched(self):
        db_diag = _FakeDb(rowcounts=[3, 1])
        ret, _, _ = self._load_retention(db_diag)
        self.assertEqual(ret.clear_old_diagnostics(days=30, batch_size=3), 4)
        self.assertEqual(db_diag.commits, 2)
        self.assertIn("DELETE FROM `tabMeta Catalog Diagnostic`", db_diag.calls[0][0])
        self.assertEqual(
            db_diag.calls[0][1], (FIXED_NOW - datetime.timedelta(days=30), 3)
        )

        db_run = _FakeDb(rowcounts=[2, 0])
        ret_run, _, _ = self._load_retention(db_run)
        self.assertEqual(ret_run.clear_old_diagnostic_runs(days=30, batch_size=2), 2)
        self.assertEqual(db_run.commits, 2)
        self.assertIn("DELETE FROM `tabMeta Catalog Diagnostic Run`", db_run.calls[0][0])
        self.assertEqual(
            db_run.calls[0][1], (FIXED_NOW - datetime.timedelta(days=30), 2)
        )

    def test_clear_old_diagnostics_zero_days_is_noop(self):
        db = _FakeDb(rowcounts=[10])
        ret, _, _ = self._load_retention(db)

        self.assertEqual(ret.clear_old_diagnostics(days=0), 0)
        self.assertEqual(ret.clear_old_diagnostic_runs(days=-5), 0)
        self.assertEqual(db.calls, [])

    def test_doctype_controllers_satisfy_log_type_protocol_and_delegate(self):
        @runtime_checkable
        class _LogType(Protocol):
            @staticmethod
            def clear_old_logs(days: int) -> None: ...

        ret, _, mods = self._load_retention(_FakeDb())
        pkg = ModuleType("doco_meta_catalog")
        pkg.__path__ = [str(APP_ROOT)]
        full_mods = {**mods, "doco_meta_catalog": pkg, "doco_meta_catalog.retention": ret}

        pub_mod = _load_module(
            "test_ctrl_pub",
            "doco_meta_catalog/doctype/meta_catalog_publication/meta_catalog_publication.py",
            full_mods,
        )
        diag_mod = _load_module(
            "test_ctrl_diag",
            "doco_meta_catalog/doctype/meta_catalog_diagnostic/meta_catalog_diagnostic.py",
            full_mods,
        )
        run_mod = _load_module(
            "test_ctrl_run",
            "doco_meta_catalog/doctype/meta_catalog_diagnostic_run/meta_catalog_diagnostic_run.py",
            full_mods,
        )

        self.assertTrue(issubclass(pub_mod.MetaCatalogPublication, _LogType))
        self.assertTrue(issubclass(diag_mod.MetaCatalogDiagnostic, _LogType))
        self.assertTrue(issubclass(run_mod.MetaCatalogDiagnosticRun, _LogType))

        with (
            patch.dict(sys.modules, full_mods),
            patch.object(ret, "clear_old_publications", return_value=11) as pub_fn,
            patch.object(ret, "clear_old_diagnostics", return_value=22) as diag_fn,
            patch.object(ret, "clear_old_diagnostic_runs", return_value=3) as run_fn,
        ):
            self.assertEqual(pub_mod.MetaCatalogPublication.clear_old_logs(), 11)
            self.assertEqual(diag_mod.MetaCatalogDiagnostic.clear_old_logs(days=45), 22)
            self.assertEqual(run_mod.MetaCatalogDiagnosticRun.clear_old_logs(15), 3)

        pub_fn.assert_called_once_with(days=30)
        diag_fn.assert_called_once_with(days=45)
        run_fn.assert_called_once_with(days=15)

    def test_cleanup_old_records_uses_defaults_and_respects_log_settings(self):
        db = _FakeDb(
            config_days={
                "Meta Catalog Publication": 60,
                "Meta Catalog Diagnostic": 0,
            }
        )
        ret, _, mods = self._load_retention(db)
        pkg = ModuleType("doco_meta_catalog")
        pkg.__path__ = [str(APP_ROOT)]
        inner = ModuleType("doco_meta_catalog.doco_meta_catalog")
        inner.__path__ = [str(APP_ROOT / "doco_meta_catalog")]
        dt_pkg = ModuleType("doco_meta_catalog.doco_meta_catalog.doctype")
        dt_pkg.__path__ = [str(APP_ROOT / "doco_meta_catalog" / "doctype")]
        full_mods = {
            **mods,
            "doco_meta_catalog": pkg,
            "doco_meta_catalog.retention": ret,
            "doco_meta_catalog.doco_meta_catalog": inner,
            "doco_meta_catalog.doco_meta_catalog.doctype": dt_pkg,
        }
        pub_mod = _load_module(
            "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_publication.meta_catalog_publication",
            "doco_meta_catalog/doctype/meta_catalog_publication/meta_catalog_publication.py",
            full_mods,
        )
        diag_mod = _load_module(
            "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic.meta_catalog_diagnostic",
            "doco_meta_catalog/doctype/meta_catalog_diagnostic/meta_catalog_diagnostic.py",
            full_mods,
        )
        run_mod = _load_module(
            "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic_run.meta_catalog_diagnostic_run",
            "doco_meta_catalog/doctype/meta_catalog_diagnostic_run/meta_catalog_diagnostic_run.py",
            full_mods,
        )
        full_mods.update(
            {
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_publication": ModuleType(
                    "p1"
                ),
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_publication.meta_catalog_publication": pub_mod,
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic": ModuleType(
                    "p2"
                ),
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic.meta_catalog_diagnostic": diag_mod,
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic_run": ModuleType(
                    "p3"
                ),
                "doco_meta_catalog.doco_meta_catalog.doctype.meta_catalog_diagnostic_run.meta_catalog_diagnostic_run": run_mod,
            }
        )

        with (
            patch.dict(sys.modules, full_mods),
            patch.object(ret, "prune_processed_request_bodies", return_value=7) as prune_fn,
            patch.object(ret, "clear_old_publications", return_value=4) as pub_fn,
            patch.object(ret, "clear_old_diagnostics", return_value=0) as diag_fn,
            patch.object(ret, "clear_old_diagnostic_runs", return_value=2) as run_fn,
        ):
            summary = ret.cleanup_old_records()

        prune_fn.assert_called_once_with()
        pub_fn.assert_called_once_with(days=60)
        diag_fn.assert_called_once_with(days=0)
        run_fn.assert_called_once_with(days=30)
        self.assertEqual(
            summary,
            {
                "request_bodies_cleared": 7,
                "publications_deleted": 4,
                "diagnostics_deleted": 0,
                "diagnostic_runs_deleted": 2,
            },
        )

    def test_hooks_wires_daily_cleanup(self):
        hooks = _load_module("test_ret_hooks", "hooks.py", {})
        self.assertIn(
            "doco_meta_catalog.retention.cleanup_old_records",
            hooks.scheduler_events["daily"],
        )

    def test_retention_sql_never_uses_db_clock(self):
        source = (APP_ROOT / "retention.py").read_text()
        forbidden = (
            "NOW()",
            "DATE_SUB",
            "CURDATE",
            "CURRENT_TIMESTAMP",
            "UTC_TIMESTAMP",
            "SYSDATE",
        )
        for literal in _sql_literals(source):
            upper = literal.upper()
            for needle in forbidden:
                self.assertNotIn(needle, upper)


if __name__ == "__main__":
    unittest.main()
