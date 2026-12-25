"""生成交付数据库：导入参考资料，可选借出 RB-04。

用法：
    python scripts/prepare_data.py                 # 生成 data/lab.db（未借出 RB-04）
    python scripts/prepare_data.py --borrow-rb04   # 另外用同一套借出规则把 RB-04 借出
    python scripts/prepare_data.py --db data/other.db
"""
import argparse
import os
import sys
from datetime import date, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

REFERENCE_DIR = PROJECT_ROOT / "data" / "reference"


def main() -> int:
    parser = argparse.ArgumentParser(description="从参考资料生成本地数据库")
    parser.add_argument(
        "--db", default=str(PROJECT_ROOT / "data" / "lab.db"), help="数据库文件路径"
    )
    parser.add_argument(
        "--borrow-rb04",
        action="store_true",
        help="导入后借出 RB-04（借用人 祁昱辰，约定 2026-12-25 归还）",
    )
    args = parser.parse_args()

    # database.py 在导入时读取该变量，必须先设置再导入
    os.environ["LAB_DB_PATH"] = args.db

    from database import SessionLocal, init_db
    from services import (
        borrow_equipment,
        current_loan,
        import_reference_dir,
        list_outstanding,
        summary,
        get_duty_now,
    )

    init_db()
    with SessionLocal() as session:
        result = import_reference_dir(session, REFERENCE_DIR)
        print(
            f"导入完成：设备 {result.equipment_total} 台"
            f"（新增 {result.equipment_created}，更新 {result.equipment_updated}），"
            f"登记 {result.loans_total} 条"
            f"（新增 {result.loans_created}，更新 {result.loans_updated}），"
            f"在借 {result.outstanding} 台"
        )

        if args.borrow_rb04:
            if current_loan(session, "RB-04") is not None:
                print("RB-04 已在借，跳过借出")
            else:
                loan = borrow_equipment(
                    session,
                    asset_no="RB-04",
                    borrower="祁昱辰",
                    purpose="交付前自检：迎宾动作演示",
                    due_date=date(2026, 12, 25),
                    borrowed_at=datetime(2026, 12, 18, 17, 5),
                    teacher="陈佑楷",
                    note="交付前用本软件办理，保持在外",
                )
                print(
                    f"已借出 RB-04 给 {loan.borrower}，"
                    f"借出时间 {loan.borrowed_at:%Y-%m-%d %H:%M}，约定归还日 {loan.due_date}"
                )

        duty_now = get_duty_now(session)
        counts = summary(session, duty_now)
        print(f"当前值班时间：{duty_now:%Y-%m-%d %H:%M}")
        print(f"概览：{counts}")
        print("在借清单：" + "、".join(row["资产编号"] for row in list_outstanding(session, duty_now)))
    print(f"数据库文件：{args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
