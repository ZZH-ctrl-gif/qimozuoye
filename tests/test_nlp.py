"""验证离线整理：能给出字段和依据，缺依据时不给“整理成功”。"""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

from app.nlp import Draft, make_draft, parse_offline
from tests.base import ImportedDataCase

TODAY = date(2026, 12, 18)


class OfflineParseTest(ImportedDataCase):
    def test_borrow_with_relative_due(self) -> None:
        draft = parse_offline("周乐恒想借 DK-01 定时采样，下周一还", self.store, TODAY)
        self.assertEqual(draft.kind, "borrow")
        self.assertEqual(draft.asset_id, "DK-01")
        self.assertEqual(draft.borrower, "周乐恒")
        self.assertEqual(draft.purpose, "定时采样")
        self.assertEqual(draft.due_date, "2026-12-21")
        self.assertIn("DK-01", draft.evidence["asset_id"])

    def test_borrow_that_can_be_processed(self) -> None:
        draft = parse_offline("梁希研想借 RB-04 动作编排，12月22日还", self.store, TODAY)
        self.assertTrue(draft.ready, draft.issues)
        self.assertEqual(draft.due_date, "2026-12-22")

    def test_borrow_relative_day(self) -> None:
        draft = parse_offline("郑柏言想借 US-02 小车避障，明天还", self.store, TODAY)
        self.assertTrue(draft.ready, draft.issues)
        self.assertEqual(draft.due_date, "2026-12-19")

    def test_return_of_open_device(self) -> None:
        draft = parse_offline("蔡梓谦把 RB-03 送回来", self.store, TODAY)
        self.assertEqual(draft.kind, "return")
        self.assertEqual(draft.asset_id, "RB-03")
        self.assertTrue(draft.ready, draft.issues)

    def test_return_of_device_already_received(self) -> None:
        draft = parse_offline("谢佳宁送回 LS-04", self.store, TODAY)
        self.assertEqual(draft.kind, "return")
        self.assertFalse(draft.ready)
        self.assertTrue(any("没有未点收的记录" in item for item in draft.issues))

    def test_device_out_cannot_be_lent(self) -> None:
        draft = parse_offline("林婉晴想借 US-04 倒车提醒", self.store, TODAY)
        self.assertFalse(draft.ready)
        self.assertTrue(any("不能再次借出" in item for item in draft.issues))

    def test_ambiguous_device_needs_number(self) -> None:
        draft = parse_offline("想借一台 ESP32 做串口调试", self.store, TODAY)
        self.assertIsNone(draft.asset_id)
        self.assertFalse(draft.ready)
        self.assertTrue(any("资产编号" in item for item in draft.issues))

    def test_missing_borrower(self) -> None:
        draft = parse_offline("借 DK-04 调蓝牙", self.store, TODAY)
        self.assertFalse(draft.ready)
        self.assertTrue(any("借用人" in item for item in draft.issues))

    def test_correction_uses_last_number(self) -> None:
        draft = parse_offline("梁希研想借 DK-07，串口调试，其实是 DK-02", self.store, TODAY)
        self.assertEqual(draft.asset_id, "DK-02")
        self.assertTrue(any("多个编号" in item for item in draft.notes))

    def test_unknown_due_stays_unknown(self) -> None:
        draft = parse_offline("马彦彬想借 DK-04 调蓝牙，时间还得看排课", self.store, TODAY)
        self.assertIsNone(draft.due_date)
        self.assertTrue(any("归期未定" in item for item in draft.notes))

    def test_new_borrower_name(self) -> None:
        draft = parse_offline("顾行舟想借 RB-04 迎宾演示，12月28日还", self.store, TODAY)
        self.assertEqual(draft.borrower, "顾行舟")
        self.assertTrue(draft.ready, draft.issues)

    def test_unrecognized_sentence_is_not_success(self) -> None:
        draft = parse_offline("下午三点开会", self.store, TODAY)
        self.assertFalse(draft.ready)
        self.assertTrue(draft.issues)


class ModelFailureTest(ImportedDataCase):
    def test_offline_used_when_no_credentials(self) -> None:
        with mock.patch("app.nlp.llm_ready", return_value=False):
            draft = make_draft("蔡梓谦把 RB-03 送回来", self.store, TODAY)
        self.assertEqual(draft.source, "offline")
        self.assertTrue(draft.ready)

    def test_model_error_is_reported_not_silently_successful(self) -> None:
        with mock.patch("app.nlp.llm_ready", return_value=True), \
                mock.patch("app.nlp._call_llm", side_effect=RuntimeError("网络不通")):
            draft = make_draft("蔡梓谦把 RB-03 送回来", self.store, TODAY)
        self.assertEqual(draft.source, "llm")
        self.assertFalse(draft.ready)
        self.assertTrue(any("网络不通" in item for item in draft.issues))

    def test_model_answer_goes_through_same_cross_check(self) -> None:
        payload = {
            "kind": "borrow",
            "asset_id": "dk 1",
            "borrower": "梁希研",
            "purpose": "动作编排",
            "due_date": "2026-12-22",
            "evidence": {"asset_id": "DK-01"},
        }
        with mock.patch("app.nlp.llm_ready", return_value=True), \
                mock.patch("app.nlp._call_llm", return_value=payload):
            draft: Draft = make_draft("随便一句话", self.store, TODAY)
        self.assertEqual(draft.asset_id, "DK-01")
        self.assertFalse(draft.ready)  # DK-01 未点收，模型说也不能借
        self.assertTrue(any("不能再次借出" in item for item in draft.issues))


if __name__ == "__main__":
    unittest.main()