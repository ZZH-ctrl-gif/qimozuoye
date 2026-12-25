"""测试公用：每个用例用一份临时数据库，从值班资料副本导入。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.db import Store
from app.importer import import_sources

SOURCE_DIR = Path(__file__).resolve().parent.parent / "值班资料"
HANDOVER_DAY = "2026-12-18"


class ImportedDataCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self._tmp.name) / "test.db")
        self.report = import_sources(self.store, SOURCE_DIR)

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()