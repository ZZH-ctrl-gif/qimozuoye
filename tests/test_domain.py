"""验证借还规则：未点收不能再借、点收才算归还、旧记录仍可查、逾期按约定日算。"""
from __future__ import annotations

import unittest
from datetime import date, datetime

from app.domain import BusinessError, history_of_asset, lend, outstanding, receive, update_due
from tests.base import ImportedDataCase

HANDOVER = datetime(2026, 12, 18, 17, 30)


class LendReceiveTest(ImportedDataCase):
    def test_lend_then_blocked_until_received(self) -> None:
        loan = lend(self.store, "RB-04", "林知远", "迎宾演示", "2026-12-22", "陈佑楷", HANDOVER)
        self.assertEqual(loan.borrowed_at, "2026-12-18 17:30")
        self.assertTrue(loan.is_open)

        with self.assertRaises(BusinessError) as caught:
            lend(self.store, "RB-04", "另一位同学", "动作编排", "", "陈佑楷", HANDOVER)
        self.assertIn("不能再次借出", str(caught.exception))

        returned = receive(self.store, "RB-04", "周未", datetime(2026, 12, 19, 9, 0))
        self.assertEqual(returned.returned_at, "2026-12-19 09:00")
        self.assertEqual(returned.receive_teacher, "周未")

    def test_can_lend_again_after_receive_and_history_kept(self) -> None:
        lend(self.store, "RB-04", "林知远", "迎宾演示", "", "陈佑楷", HANDOVER)
        receive(self.store, "RB-04", "周未", datetime(2026, 12, 19, 9, 0))
        lend(self.store, "RB-04", "苏芷琳", "排练", "", "周未", datetime(2026, 12, 19, 10, 0))

        rows = history_of_asset(self.store, "RB-04")
        self.assertEqual(len(rows), 4)  # 登记簿两笔 + 本次两笔
        self.assertEqual([row["status"] for row in rows][:1], ["未归还"])
        self.assertEqual(rows[-1]["borrowed_at"], "2026-11-19 15:37")

    def test_receive_requires_open_loan(self) -> None:
        with self.assertRaises(BusinessError) as caught:
            receive(self.store, "RB-01", "周未", HANDOVER)
        self.assertIn("不在外借状态", str(caught.exception))

    def test_unknown_asset_rejected(self) -> None:
        with self.assertRaises(BusinessError):
            lend(self.store, "DK-99", "林知远", "", "", "陈佑楷", HANDOVER)

    def test_due_date_before_today_rejected(self) -> None:
        with self.assertRaises(BusinessError):
            lend(self.store, "RB-04", "林知远", "", "2026-12-01", "陈佑楷", HANDOVER)

    def test_bad_due_format_rejected(self) -> None:
        with self.assertRaises(BusinessError):
            lend(self.store, "RB-04", "林知远", "", "下周一", "陈佑楷", HANDOVER)


class OutstandingTest(ImportedDataCase):
    def test_seven_devices_out_at_handover(self) -> None:
        rows = outstanding(self.store, date(2026, 12, 18))
        self.assertEqual(len(rows), 7)
        by_asset = {row["asset_id"]: row for row in rows}
        self.assertEqual(by_asset["RB-03"]["status"], "今日到期")
        self.assertEqual(by_asset["US-04"]["status"], "归期未知")
        self.assertEqual(by_asset["DK-01"]["status"], "在借")

    def test_overdue_days(self) -> None:
        rows = {row["asset_id"]: row for row in outstanding(self.store, date(2026, 12, 20))}
        self.assertEqual(rows["RB-03"]["status"], "逾期 2 天")

    def test_due_date_correction(self) -> None:
        loan = self.store.open_loan("US-04")
        updated = update_due(self.store, loan.id, "2026-12-25", datetime(2026, 12, 18, 18, 0))
        self.assertEqual(updated.due_date, "2026-12-25")

    def test_returned_record_due_is_locked(self) -> None:
        loan = self.store.open_loan("DK-08")
        self.assertIsNone(loan)  # 12-18 11:43 已点收
        closed = self.store.loans_of_asset("DK-08")[0]
        with self.assertRaises(BusinessError) as caught:
            update_due(self.store, closed.id, "2026-12-30")
        self.assertIn("历史记录不再更改", str(caught.exception))


if __name__ == "__main__":
    unittest.main()