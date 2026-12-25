"""业务层：借还规则、台账导入、交接概览，界面只调用这里。

三条硬规则（来自值班要求）：
1. 老师实际交付才算借出，实际点收才算归还，两次都要留时间；
2. 一件设备未收回就不能再借；
3. 约定日期到了、同学在群里说还了，都不改变账，必须点收。
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database import Equipment, Loan, SessionLocal, Setting
from schemas import HANDOVER_AT

SETTING_DUTY_NOW = "duty_now"
SETTING_HANDOVER = "handover_at"
DATETIME_FMT = "%Y-%m-%d %H:%M"
DATE_FMT = "%Y-%m-%d"


class ServiceError(Exception):
    """业务规则不满足；消息可以直接展示给值班老师。"""


# ── 时间与格式 ──


def parse_dt(text: str) -> datetime:
    text = (text or "").strip()
    for fmt in (DATETIME_FMT, "%Y-%m-%d %H:%M:%S", DATE_FMT):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ServiceError(f"时间格式看不懂：{text!r}，应为 YYYY-MM-DD HH:MM")


def parse_date(text: str) -> Optional[date]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, DATE_FMT).date()
    except ValueError as exc:
        raise ServiceError(f"日期格式看不懂：{text!r}，应为 YYYY-MM-DD") from exc


def format_dt(value: Optional[datetime]) -> str:
    return value.strftime(DATETIME_FMT) if value else "未点收"


def format_date(value: Optional[date]) -> str:
    return value.strftime(DATE_FMT) if value else "未约定"


def _required(value, message: str) -> str:
    text = (value or "").strip() if isinstance(value, str) else value
    if not text:
        raise ServiceError(message)
    return text


# ── 值班时间 ──


def get_handover_at(session: Session) -> datetime:
    """交接时点：默认取资料里的 2026-12-18 17:00，可在界面按便笺修改。"""
    row = session.get(Setting, SETTING_HANDOVER)
    if row and row.value.strip():
        return parse_dt(row.value)
    return HANDOVER_AT


def set_handover_at(session: Session, moment: datetime) -> None:
    row = session.get(Setting, SETTING_HANDOVER)
    if row is None:
        session.add(Setting(key=SETTING_HANDOVER, value=format_dt(moment)))
    else:
        row.value = format_dt(moment)
    session.commit()


def get_duty_now(session: Session) -> datetime:
    """当前值班时间：未单独设置时跟随交接时点，用于判断逾期。"""
    row = session.get(Setting, SETTING_DUTY_NOW)
    if row and row.value.strip():
        return parse_dt(row.value)
    return get_handover_at(session)


def set_duty_now(session: Session, moment: datetime) -> None:
    row = session.get(Setting, SETTING_DUTY_NOW)
    if row is None:
        session.add(Setting(key=SETTING_DUTY_NOW, value=format_dt(moment)))
    else:
        row.value = format_dt(moment)
    session.commit()


# ── 台账与登记 ──


def get_equipment(session: Session, asset_no: str) -> Optional[Equipment]:
    asset_no = (asset_no or "").strip().upper()
    return session.scalar(select(Equipment).where(Equipment.asset_no == asset_no))


def list_equipment(session: Session, keyword: str = "") -> list[Equipment]:
    statement = select(Equipment).order_by(Equipment.asset_no)
    rows = session.scalars(statement).all()
    keyword = (keyword or "").strip()
    if not keyword:
        return list(rows)
    return [
        row
        for row in rows
        if keyword in row.asset_no or keyword in row.name or keyword in row.model
        or keyword in row.home_location
    ]


def current_loan(session: Session, asset_no: str) -> Optional[Loan]:
    """返回该设备尚未点收的那一笔；没有则 None。"""
    equipment = get_equipment(session, asset_no)
    if equipment is None:
        raise ServiceError(f"台账里没有设备 {asset_no}，请先核对编号")
    return session.scalar(
        select(Loan)
        .where(Loan.equipment_id == equipment.id, Loan.returned_at.is_(None))
        .order_by(Loan.id.desc())
    )


def borrow_equipment(
    session: Session,
    *,
    asset_no: str,
    borrower: str,
    purpose: str,
    due_date: Optional[date],
    borrowed_at: datetime,
    teacher: str,
    register_ref: Optional[str] = None,
    note: str = "",
) -> Loan:
    """办理借出。设备必须在台账里、当前没有未收回记录，且借用人、交付时间齐全。"""
    asset_no = _required(asset_no, "请填写资产编号").upper()
    equipment = get_equipment(session, asset_no)
    if equipment is None:
        raise ServiceError(f"台账里没有设备 {asset_no}，请核对贴纸编号")

    pending = session.scalar(
        select(Loan).where(Loan.equipment_id == equipment.id, Loan.returned_at.is_(None))
    )
    if pending is not None:
        raise ServiceError(
            f"{asset_no} 尚未收回（{pending.borrower} 于 {format_dt(pending.borrowed_at)} 借出），不能再次借出"
        )

    borrower = _required(borrower, "请填写借用人")
    teacher = _required(teacher, "请填写经手老师")
    if not isinstance(borrowed_at, datetime):
        raise ServiceError("借出时间必须是具体到分钟的日期时间")
    if due_date is not None and due_date < borrowed_at.date():
        raise ServiceError(
            f"约定归还日 {format_date(due_date)} 早于借出日 {format_date(borrowed_at.date())}"
        )
    if register_ref:
        exists = session.scalar(select(Loan).where(Loan.register_ref == register_ref))
        if exists is not None:
            raise ServiceError(f"登记行 {register_ref} 已经存在，不能重复登记")

    loan = Loan(
        equipment_id=equipment.id,
        register_ref=register_ref or None,
        borrower=borrower,
        purpose=(purpose or "").strip(),
        borrowed_at=borrowed_at,
        borrowed_by_teacher=teacher,
        due_date=due_date,
        note=(note or "").strip(),
    )
    session.add(loan)
    session.commit()
    return loan


def return_equipment(
    session: Session,
    *,
    asset_no: str,
    returned_at: datetime,
    teacher: str,
    note: str = "",
) -> Loan:
    """办理归还。必须有未收回记录，且点收时间不早于借出时间。"""
    asset_no = _required(asset_no, "请填写资产编号").upper()
    loan = current_loan(session, asset_no)
    if loan is None:
        raise ServiceError(f"{asset_no} 当前没有未收回的借用记录，无法点收")
    teacher = _required(teacher, "请填写点收老师")
    if returned_at < loan.borrowed_at:
        raise ServiceError(
            f"点收时间 {format_dt(returned_at)} 早于借出时间 {format_dt(loan.borrowed_at)}"
        )
    loan.returned_at = returned_at
    loan.returned_by_teacher = teacher
    if note.strip():
        loan.note = f"{loan.note}；{note.strip()}" if loan.note else note.strip()
    session.commit()
    return loan


def revert_return(
    session: Session, *, loan_id: int, operator: str, reason: str = ""
) -> Loan:
    """撤销误点收：只允许该设备最近一次点收，且设备当前没有未收回记录。"""
    loan = session.get(Loan, loan_id)
    if loan is None:
        raise ServiceError("找不到这条登记")
    if loan.returned_at is None:
        raise ServiceError("这条记录还没有点收，不能撤销")
    operator = _required(operator, "请填写操作人")
    latest = session.scalar(
        select(Loan)
        .where(Loan.equipment_id == loan.equipment_id, Loan.returned_at.is_not(None))
        .order_by(Loan.returned_at.desc(), Loan.id.desc())
    )
    if latest is None or latest.id != loan.id:
        raise ServiceError("只能撤销该设备最近一次点收")
    pending = session.scalar(
        select(Loan).where(
            Loan.equipment_id == loan.equipment_id, Loan.returned_at.is_(None)
        )
    )
    if pending is not None:
        raise ServiceError("该设备已有未收回记录，请先处理后再撤销")
    loan.returned_at = None
    loan.returned_by_teacher = ""
    text = f"撤销点收：{reason.strip() or '更正误点收'}（{operator} {format_dt(datetime.now())}）"
    loan.note = f"{loan.note}；{text}" if loan.note else text
    session.commit()
    return loan


# ── 查询视图 ──


def loan_view(loan: Loan, as_of: datetime) -> dict:
    equipment = loan.equipment
    due = loan.due_date
    overdue_days = 0
    if loan.returned_at is None and due is not None and as_of.date() > due:
        overdue_days = (as_of.date() - due).days
    return {
        "记录ID": loan.id,
        "登记行": loan.register_ref or "—",
        "资产编号": equipment.asset_no,
        "设备名称": equipment.name,
        "型号": equipment.model,
        "借用人": loan.borrower,
        "用途": loan.purpose or "—",
        "借出时间": format_dt(loan.borrowed_at),
        "经手老师": loan.borrowed_by_teacher or "—",
        "约定归还日": format_date(due),
        "点收时间": format_dt(loan.returned_at),
        "点收老师": loan.returned_by_teacher or "—",
        "状态": "在借" if loan.returned_at is None else "已归还",
        "逾期天数": overdue_days,
        "备注": loan.note or "—",
    }


def list_outstanding(session: Session, as_of: datetime) -> list[dict]:
    loans = session.scalars(
        select(Loan).where(Loan.returned_at.is_(None)).order_by(Loan.borrowed_at, Loan.id)
    ).all()
    return [loan_view(loan, as_of) for loan in loans]


def list_last_returns(session: Session) -> list[dict]:
    """每台设备最近一次点收的记录，用于更正误点收。"""
    loans = session.scalars(
        select(Loan)
        .where(Loan.returned_at.is_not(None))
        .order_by(Loan.returned_at.desc(), Loan.id.desc())
    ).all()
    seen: set[int] = set()
    rows = []
    for loan in loans:
        if loan.equipment_id in seen:
            continue
        seen.add(loan.equipment_id)
        rows.append(loan_view(loan, loan.returned_at))
    return rows


def outstanding_csv(rows: list[dict], as_of: datetime) -> str:
    """交接单 CSV 文本（带 BOM，Excel 打开不乱码）；只包含当前在借设备。"""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["交接时点", format_dt(as_of)])
    writer.writerow(["在借数量", len(rows)])
    writer.writerow([])
    writer.writerow(
        [
            "资产编号", "设备名称", "型号", "借用人", "用途",
            "借出时间", "经手老师", "约定归还日", "逾期天数", "登记行",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row["资产编号"], row["设备名称"], row["型号"], row["借用人"], row["用途"],
                row["借出时间"], row["经手老师"], row["约定归还日"],
                row["逾期天数"] or 0, row["登记行"],
            ]
        )
    return "\ufeff" + buffer.getvalue()


def list_loans(
    session: Session,
    *,
    keyword: str = "",
    status: str = "all",
    as_of: Optional[datetime] = None,
) -> list[dict]:
    """status: all / outstanding / returned。按借出时间倒序。"""
    statement = select(Loan).order_by(Loan.borrowed_at.desc(), Loan.id.desc())
    if status == "outstanding":
        statement = statement.where(Loan.returned_at.is_(None))
    elif status == "returned":
        statement = statement.where(Loan.returned_at.is_not(None))
    loans = session.scalars(statement).all()
    as_of = as_of or datetime.now()
    views = [loan_view(loan, as_of) for loan in loans]
    keyword = (keyword or "").strip()
    if not keyword:
        return views
    return [
        view
        for view in views
        if any(keyword in str(value) for value in view.values())
    ]


def equipment_history(session: Session, asset_no: str) -> list[dict]:
    equipment = get_equipment(session, asset_no)
    if equipment is None:
        raise ServiceError(f"台账里没有设备 {asset_no}")
    loans = sorted(equipment.loans, key=lambda loan: loan.borrowed_at)
    return [loan_view(loan, datetime.now()) for loan in loans]


def summary(session: Session, as_of: datetime) -> dict:
    equipment_total = session.scalar(select(func.count()).select_from(Equipment)) or 0
    loan_total = session.scalar(select(func.count()).select_from(Loan)) or 0
    outstanding = session.scalars(
        select(Loan).where(Loan.returned_at.is_(None))
    ).all()
    overdue = [
        loan
        for loan in outstanding
        if loan.due_date is not None and as_of.date() > loan.due_date
    ]
    no_due = [loan for loan in outstanding if loan.due_date is None]
    return {
        "设备总数": equipment_total,
        "登记总数": loan_total,
        "在借": len(outstanding),
        "逾期": len(overdue),
        "未约定归期": len(no_due),
        "已归还": loan_total - len(outstanding),
    }


# ── 台账导入 ──


@dataclass
class ImportResult:
    equipment_total: int
    equipment_created: int
    equipment_updated: int
    loans_total: int
    loans_created: int
    loans_updated: int
    outstanding: int


def _read_csv(path: Path) -> list[dict]:
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _cell(row: dict, key: str) -> str:
    value = row.get(key, "")
    return (value or "").strip()


def import_reference_data(
    session: Session, equipment_csv: Path, loan_csv: Path
) -> ImportResult:
    """带回滚的导入入口：任何一行不合法都不留下半套数据。"""
    try:
        return _import_reference_data(session, equipment_csv, loan_csv)
    except Exception:
        session.rollback()
        raise


def _import_reference_data(
    session: Session, equipment_csv: Path, loan_csv: Path
) -> ImportResult:
    """把两份参考 CSV 导入本地库；按资产编号、登记行号更新，重复导入不产生重复记录。"""
    equipment_rows = _read_csv(equipment_csv)
    loan_rows = _read_csv(loan_csv)
    if not equipment_rows:
        raise ServiceError("设备台账是空的，请检查文件")
    if not loan_rows:
        raise ServiceError("借用登记簿是空的，请检查文件")

    created = updated = 0
    for index, row in enumerate(equipment_rows, start=2):
        asset_no = _cell(row, "资产编号").upper()
        if not asset_no:
            raise ServiceError(f"设备台账第 {index} 行缺少资产编号")
        equipment = session.scalar(
            select(Equipment).where(Equipment.asset_no == asset_no)
        )
        fields = {
            "name": _cell(row, "设备名称"),
            "model": _cell(row, "型号或套件标识"),
            "home_location": _cell(row, "归位位置"),
        }
        if equipment is None:
            session.add(Equipment(asset_no=asset_no, **fields))
            created += 1
        else:
            for key, value in fields.items():
                setattr(equipment, key, value)
            updated += 1
    session.flush()

    loan_created = loan_updated = 0
    for index, row in enumerate(loan_rows, start=2):
        register_ref = _cell(row, "登记页码行号")
        asset_no = _cell(row, "资产编号").upper()
        if not register_ref:
            raise ServiceError(f"借用登记簿第 {index} 行缺少登记页码行号")
        if not asset_no:
            raise ServiceError(f"借用登记簿第 {index} 行缺少资产编号")
        equipment = session.scalar(
            select(Equipment).where(Equipment.asset_no == asset_no)
        )
        if equipment is None:
            raise ServiceError(
                f"借用登记簿第 {index} 行的 {asset_no} 不在设备台账里，请先核对资料"
            )
        borrowed_at = parse_dt(_cell(row, "借出签认时间"))
        due_text = _cell(row, "约定归还日")
        returned_text = _cell(row, "点收签认时间")
        fields = {
            "equipment_id": equipment.id,
            "borrower": _cell(row, "借用人（化名）"),
            "purpose": _cell(row, "用途"),
            "borrowed_at": borrowed_at,
            "borrowed_by_teacher": _cell(row, "经手老师"),
            "due_date": parse_date(due_text),
            "returned_at": parse_dt(returned_text) if returned_text else None,
            "returned_by_teacher": _cell(row, "点收老师"),
        }
        if not fields["borrower"]:
            raise ServiceError(f"借用登记簿第 {index} 行缺少借用人")
        if fields["returned_at"] and fields["returned_at"] < borrowed_at:
            raise ServiceError(
                f"借用登记簿第 {index} 行点收时间早于借出时间，请核对资料"
            )
        loan = session.scalar(select(Loan).where(Loan.register_ref == register_ref))
        if loan is None:
            session.add(Loan(register_ref=register_ref, **fields))
            loan_created += 1
        else:
            for key, value in fields.items():
                setattr(loan, key, value)
            loan_updated += 1

    session.commit()

    total_equipment = session.scalar(select(func.count()).select_from(Equipment)) or 0
    total_loans = session.scalar(select(func.count()).select_from(Loan)) or 0
    outstanding = (
        session.scalar(
            select(func.count()).select_from(Loan).where(Loan.returned_at.is_(None))
        )
        or 0
    )
    return ImportResult(
        equipment_total=total_equipment,
        equipment_created=created,
        equipment_updated=updated,
        loans_total=total_loans,
        loans_created=loan_created,
        loans_updated=loan_updated,
        outstanding=outstanding,
    )


def import_reference_dir(session: Session, reference_dir: Path) -> ImportResult:
    return import_reference_data(
        session,
        reference_dir / "设备台账.csv",
        reference_dir / "借用登记簿.csv",
    )
