"""业务规则自动验证。

运行：python -m unittest discover -s tests -v
覆盖：参考资料导入、交接在借清单、未收回不能再借、点收规则、
      归还后再借与历史、导入幂等与资料校验、自然语言整理（离线/模型失败）。
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.environ["LAB_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "test.db")

from ai import AIError, extract_borrow_draft, extract_return_draft  # noqa: E402
from database import Base, SessionLocal, engine  # noqa: E402
from schemas import ENGINE_OFFLINE, HANDOVER_AT  # noqa: E402
from services import (  # noqa: E402
    ServiceError,
    borrow_equipment,
    equipment_history,
    import_reference_data,
    import_reference_dir,
    list_equipment,
    list_outstanding,
    return_equipment,
    summary,
)

REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"
OFFLINE_ENV = {"COURSE_BASE_URL": "", "COURSE_API_KEY": "", "COURSE_MODEL": ""}
BORROW_AT = datetime(2026, 12, 18, 17, 5)


class RulesTest(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.session = SessionLocal()
        import_reference_dir(self.session, REFERENCE_DIR)

    def tearDown(self):
        self.session.close()

    def _borrow(self, asset_no, borrower="测试乙", due=None, borrowed_at=BORROW_AT):
        return borrow_equipment(
            self.session,
            asset_no=asset_no,
            borrower=borrower,
            purpose="测试",
            due_date=due,
            borrowed_at=borrowed_at,
            teacher="陈佑楷",
        )

    # ── 导入与交接账 ──

    def test_import_counts(self):
        counts = summary(self.session, HANDOVER_AT)
        self.assertEqual(counts["设备总数"], 36)
        self.assertEqual(counts["登记总数"], 72)
        self.assertEqual(counts["在借"], 7)

    def test_outstanding_after_handover(self):
        rows = list_outstanding(self.session, HANDOVER_AT)
        self.assertEqual(
            {row["资产编号"] for row in rows},
            {"RB-03", "US-04", "DK-01", "MT-01", "UG-02", "TH-04", "DK-06"},
        )

    def test_overdue_and_no_due(self):
        by_no = {row["资产编号"]: row for row in list_outstanding(self.session, HANDOVER_AT)}
        self.assertEqual(by_no["MT-01"]["逾期天数"], 1)
        self.assertEqual(by_no["RB-03"]["约定归还日"], "2026-12-18")
        self.assertEqual(by_no["RB-03"]["逾期天数"], 0)
        self.assertEqual(by_no["US-04"]["约定归还日"], "未约定")
        self.assertEqual(by_no["TH-04"]["约定归还日"], "未约定")

    def test_handover_default_and_override(self):
        from services import get_duty_now, get_handover_at, set_duty_now, set_handover_at

        self.assertEqual(get_handover_at(self.session), HANDOVER_AT)
        self.assertEqual(get_duty_now(self.session), HANDOVER_AT)
        set_handover_at(self.session, datetime(2026, 12, 19, 9, 0))
        self.assertEqual(get_duty_now(self.session), datetime(2026, 12, 19, 9, 0))
        set_duty_now(self.session, datetime(2026, 12, 19, 10, 0))
        self.assertEqual(get_duty_now(self.session), datetime(2026, 12, 19, 10, 0))

    def test_export_outstanding_csv(self):
        from services import outstanding_csv

        rows = list_outstanding(self.session, HANDOVER_AT)
        text = outstanding_csv(rows, HANDOVER_AT)
        self.assertTrue(text.startswith("\ufeff"))
        self.assertIn("逾期天数", text)
        for row in rows:
            self.assertIn(row["资产编号"], text)
        self.assertNotIn("已归还", text)

    def test_revert_last_return(self):
        from services import current_loan, list_last_returns, revert_return

        return_equipment(
            self.session,
            asset_no="DK-01",
            returned_at=datetime(2026, 12, 18, 17, 10),
            teacher="陈佑楷",
        )
        target = next(
            r for r in list_last_returns(self.session) if r["资产编号"] == "DK-01"
        )
        loan = revert_return(
            self.session,
            loan_id=target["记录ID"],
            operator="陈佑楷",
            reason="点收错设备",
        )
        self.assertIsNone(loan.returned_at)
        self.assertIn("撤销点收", loan.note)
        self.assertIsNotNone(current_loan(self.session, "DK-01"))

    def test_revert_blocked(self):
        from services import ServiceError, current_loan, list_last_returns, revert_return

        pending = current_loan(self.session, "DK-01")
        with self.assertRaises(ServiceError) as raised:
            revert_return(self.session, loan_id=pending.id, operator="陈佑楷")
        self.assertIn("还没有点收", str(raised.exception))

        returned = next(
            r for r in list_last_returns(self.session) if r["资产编号"] == "DK-01"
        )
        with self.assertRaises(ServiceError) as raised:
            revert_return(
                self.session, loan_id=returned["记录ID"], operator="陈佑楷"
            )
        self.assertIn("未收回记录", str(raised.exception))

    def test_import_is_idempotent(self):
        result = import_reference_dir(self.session, REFERENCE_DIR)
        self.assertEqual(result.equipment_total, 36)
        self.assertEqual(result.loans_total, 72)
        self.assertEqual(result.equipment_created, 0)
        self.assertEqual(result.loans_created, 0)
        self.assertEqual(result.outstanding, 7)

    def test_import_rejects_unknown_asset(self):
        temp = Path(tempfile.mkdtemp())
        equipment_csv = temp / "equipment.csv"
        loan_csv = temp / "loans.csv"
        equipment_csv.write_text(
            "资产编号,设备名称,型号或套件标识,归位位置,资料性质\n"
            "DK-01,开发板,ESP32-DevKitC,嵌入式区 A1,虚构教学数据\n",
            encoding="utf-8-sig",
        )
        loan_csv.write_text(
            "登记页码行号,资产编号,借用人（化名）,用途,借出签认时间,经手老师,约定归还日,"
            "点收签认时间,点收老师,资料性质\n"
            "07-01,XX-99,测试,用途,2026-12-18 17:00,陈佑楷,,,\n",
            encoding="utf-8-sig",
        )
        with self.assertRaises(ServiceError) as raised:
            import_reference_data(self.session, equipment_csv, loan_csv)
        self.assertIn("不在设备台账", str(raised.exception))

    # ── 借出规则 ──

    def test_cannot_borrow_while_outstanding(self):
        with self.assertRaises(ServiceError) as raised:
            self._borrow("RB-03")
        self.assertIn("尚未收回", str(raised.exception))

    def test_borrow_unknown_asset_rejected(self):
        with self.assertRaises(ServiceError) as raised:
            self._borrow("XX-99")
        self.assertIn("台账里没有", str(raised.exception))

    def test_borrow_due_before_borrow_rejected(self):
        with self.assertRaises(ServiceError) as raised:
            self._borrow("RB-04", due=date(2026, 12, 17))
        self.assertIn("早于借出日", str(raised.exception))

    def test_borrow_requires_borrower(self):
        with self.assertRaises(ServiceError) as raised:
            self._borrow("RB-04", borrower="  ")
        self.assertIn("借用人", str(raised.exception))

    # ── 归还规则与历史 ──

    def test_return_then_reborrow_and_history(self):
        returned = return_equipment(
            self.session,
            asset_no="DK-01",
            returned_at=datetime(2026, 12, 18, 17, 10),
            teacher="陈佑楷",
        )
        self.assertEqual(returned.borrower, "周乐恒")
        loan = self._borrow("DK-01", borrower="测试丙", due=date(2026, 12, 21))
        self.assertIsNotNone(loan.id)

        history = equipment_history(self.session, "DK-01")
        self.assertEqual(len(history), 4)
        self.assertEqual(history[-1]["状态"], "在借")
        self.assertEqual(history[-1]["借用人"], "测试丙")

    def test_cannot_return_non_outstanding(self):
        with self.assertRaises(ServiceError) as raised:
            return_equipment(
                self.session,
                asset_no="MT-02",
                returned_at=datetime(2026, 12, 18, 17, 0),
                teacher="陈佑楷",
            )
        self.assertIn("没有未收回", str(raised.exception))

    def test_return_before_borrow_rejected(self):
        with self.assertRaises(ServiceError) as raised:
            return_equipment(
                self.session,
                asset_no="DK-01",
                returned_at=datetime(2026, 12, 13, 9, 0),
                teacher="陈佑楷",
            )
        self.assertIn("早于借出时间", str(raised.exception))


class AITest(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.session = SessionLocal()
        import_reference_dir(self.session, REFERENCE_DIR)
        self.equipment_rows = list_equipment(self.session)

    def tearDown(self):
        self.session.close()

    def test_offline_draft_from_sentence(self):
        with mock.patch.dict(os.environ, OFFLINE_ENV):
            draft = extract_borrow_draft(
                "周乐恒想借 DK-01，串口调试，下周一还", self.equipment_rows, HANDOVER_AT
            )
        self.assertEqual(draft.asset_no, "DK-01")
        self.assertEqual(draft.borrower, "周乐恒")
        self.assertEqual(draft.due_date, date(2026, 12, 21))
        self.assertEqual(draft.engine, ENGINE_OFFLINE)
        self.assertTrue(any("未调用模型" in note for note in draft.notes))

    def test_offline_ambiguous_model_has_no_asset_no(self):
        with mock.patch.dict(os.environ, OFFLINE_ENV):
            draft = extract_borrow_draft(
                "想借一块 ESP32，下周一还", self.equipment_rows, HANDOVER_AT
            )
        self.assertEqual(draft.asset_no, "")
        self.assertTrue(any("请指定资产编号" in note for note in draft.notes))

    def test_model_failure_is_marked_not_success(self):
        with mock.patch("ai.ai_available", return_value=True), mock.patch(
            "ai._chat", side_effect=AIError("模拟失败")
        ):
            draft = extract_borrow_draft(
                "周乐恒想借 DK-01，下周一还", self.equipment_rows, HANDOVER_AT
            )
        self.assertEqual(draft.engine, ENGINE_OFFLINE)
        self.assertTrue(any("模型整理失败" in note for note in draft.notes))

    def test_return_draft_matches_outstanding(self):
        outstanding = list_outstanding(self.session, HANDOVER_AT)
        draft = extract_return_draft("RB-03 还在他们那儿", outstanding)
        self.assertEqual(draft.asset_no, "RB-03")

        missing = extract_return_draft("LS-04 放回透明盒了", outstanding)
        self.assertEqual(missing.asset_no, "LS-04")
        self.assertTrue(any("不在在借" in note for note in missing.notes))


if __name__ == "__main__":
    unittest.main()
