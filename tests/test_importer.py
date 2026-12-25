"""验证：两份 CSV 能一次导入，重复导入不重复记账，已点收/未点收能区分。"""
from __future__ import annotations

import unittest

from app.importer import import_sources
from tests.base import SOURCE_DIR, ImportedDataCase


class ImportTest(ImportedDataCase):
    def test_counts(self) -> None:
        counts = self.store.counts()
        self.assertEqual(counts["equipment"], 36)
        self.assertEqual(counts["loans"], 72)
        self.assertEqual(counts["open"], 7)

    def test_no_warning_on_clean_data(self) -> None:
        self.assertEqual(self.report.warnings, [])

    def test_reimport_is_idempotent(self) -> None:
        again = import_sources(self.store, SOURCE_DIR)
        self.assertEqual(again.loans_added, 0)
        self.assertEqual(again.loans_skipped, 72)
        self.assertEqual(self.store.counts()["loans"], 72)

    def test_open_devices_match_handover(self) -> None:
        self.assertEqual(
            sorted(loan.asset_id for loan in self.store.open_loans()),
            ["DK-01", "DK-06", "MT-01", "RB-03", "TH-04", "UG-02", "US-04"],
        )

    def test_blank_due_date_is_unknown(self) -> None:
        self.assertIsNone(self.store.open_loan("US-04").due_date)
        self.assertEqual(self.store.open_loan("RB-03").due_date, "2026-12-18")


if __name__ == "__main__":
    unittest.main()