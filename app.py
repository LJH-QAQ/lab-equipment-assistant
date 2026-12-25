"""实训室设备借用与归还管理助手 —— Streamlit 入口。

启动：streamlit run app.py

界面只做展示与交互；借还规则、导入、查询都在 services.py，
自然语言整理在 ai.py，数据表在 database.py。
"""
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="实训室设备借用与归还助手", page_icon="🧰", layout="wide")

from ai import AIError, ai_available, extract_borrow_draft, extract_return_draft
from database import DATA_DIR, DB_PATH, SessionLocal, init_db
from schemas import ENGINE_AI, BorrowDraft
from services import (
    ServiceError,
    borrow_equipment,
    current_loan,
    equipment_history,
    format_date,
    format_dt,
    get_duty_now,
    import_reference_data,
    import_reference_dir,
    list_equipment,
    list_loans,
    list_outstanding,
    loan_view,
    return_equipment,
    set_duty_now,
    summary,
)

REFERENCE_DIR = Path(__file__).resolve().parent / "data" / "reference"


@st.cache_resource
def bootstrap() -> None:
    init_db()


bootstrap()


def flash(kind: str, message: str) -> None:
    st.session_state["flash"] = (kind, message)


def show_flash() -> None:
    if "flash" in st.session_state:
        kind, message = st.session_state.pop("flash")
        getattr(st, kind)(message)


def frame(rows: list[dict], empty: str = "没有记录") -> None:
    if not rows:
        st.info(empty)
        return
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


show_flash()

with SessionLocal() as _session:
    duty_now = get_duty_now(_session)
    counts = summary(_session, duty_now)

# ── 侧栏 ──

st.sidebar.title("值班台")
st.sidebar.caption(f"数据库：{DB_PATH}")
if ai_available():
    st.sidebar.success("课程模型已配置：自然语言整理会调用模型")
else:
    st.sidebar.warning("未配置课程模型：整理改用离线规则，必须人工核对")

st.sidebar.subheader("值班时间")
duty_date = st.sidebar.date_input("日期", value=duty_now.date())
duty_time = st.sidebar.time_input("时间", value=duty_now.time())
if st.sidebar.button("设为当前值班时间"):
    with SessionLocal() as session:
        set_duty_now(session, datetime.combine(duty_date, duty_time))
    flash("success", f"值班时间已设为 {format_dt(datetime.combine(duty_date, duty_time))}")
    st.rerun()

st.sidebar.divider()
st.sidebar.metric("在借设备", counts["在借"])
st.sidebar.metric("逾期", counts["逾期"])
st.sidebar.metric("未约定归期", counts["未约定归期"])

st.title("实训室设备借用与归还助手")
st.caption(
    f"按 {format_dt(duty_now)} 的交接账办理。实际交付才算借出，实际点收才算归还；"
    "约定日期到了、群里说还了，都不自动改账。"
)

tab_overview, tab_borrow, tab_return, tab_history, tab_ledger, tab_import = st.tabs(
    ["交接概览", "办理借出", "办理归还", "设备与历史", "全部登记", "数据导入"]
)

# ── 交接概览 ──

with tab_overview:
    columns = st.columns(4)
    columns[0].metric("设备总数", counts["设备总数"])
    columns[1].metric("在借", counts["在借"])
    columns[2].metric("已归还记录", counts["已归还"])
    columns[3].metric("登记总数", counts["登记总数"])

    with SessionLocal() as session:
        outstanding = list_outstanding(session, duty_now)

    overdue = [row for row in outstanding if row["逾期天数"] > 0]
    no_due = [row for row in outstanding if row["约定归还日"] == "未约定"]
    if overdue:
        st.error(
            "逾期：" + "；".join(
                f"{row['资产编号']}（{row['借用人']}，约定 {row['约定归还日']}，"
                f"逾期 {row['逾期天数']} 天）"
                for row in overdue
            )
        )
    if no_due:
        st.warning(
            "未约定归期：" + "、".join(f"{row['资产编号']}（{row['借用人']}）" for row in no_due)
        )

    st.subheader("在借清单")
    frame(outstanding, "当前没有在外设备，所有设备都在柜。")
    st.caption("在借 = 还没有点收签认时间。约定归期已到但未点收的，仍算在借。")

# ── 办理借出 ──

with SessionLocal() as _session:
    equipment_rows = list_equipment(_session)
asset_options = ["— 请选择 —"] + [row.asset_no for row in equipment_rows]
asset_labels = {row.asset_no: f"{row.asset_no} · {row.name} {row.model}" for row in equipment_rows}

with tab_borrow:
    st.subheader("把原话整理成草案（AI 整理，必须核对）")
    st.caption(
        "整理只生成草案，不会写进登记簿；确认借出时以表单里的内容为准。"
        "整理失败会明确提示，不能当作成功。"
    )
    text = st.text_area(
        "原话",
        placeholder="例：周乐恒想借一块 ESP32，DK-01，串口调试，下周一还",
        key="borrow_text",
    )
    if st.button("整理成草案", type="primary"):
        try:
            draft = extract_borrow_draft(text, equipment_rows, duty_now)
        except AIError as exc:
            st.session_state.pop("borrow_draft", None)
            st.error(f"整理失败：{exc}。可以改用手工填写。")
        else:
            st.session_state["borrow_draft"] = draft
            st.session_state["borrow_draft_version"] = (
                st.session_state.get("borrow_draft_version", 0) + 1
            )

    draft: BorrowDraft | None = st.session_state.get("borrow_draft")
    version = st.session_state.get("borrow_draft_version", 0)

    if draft is not None:
        if draft.engine == ENGINE_AI:
            st.success("模型已整理出草案，请逐项核对后再借出。")
        else:
            st.warning("本次未使用模型，草案来自离线规则，请逐项核对。")
        for note in draft.notes:
            st.caption(f"· {note}")
        st.caption(f"原话留档：{draft.raw_text}")

    st.subheader("核对并借出")
    form_columns = st.columns(2)
    default_asset = draft.asset_no if draft and draft.asset_no in asset_labels else "— 请选择 —"
    asset_no = form_columns[0].selectbox(
        "资产编号",
        asset_options,
        index=asset_options.index(default_asset),
        format_func=lambda value: asset_labels.get(value, value),
        key=f"borrow_asset_{version}",
    )
    borrower = form_columns[1].text_input(
        "借用人（化名）", value=draft.borrower if draft else "", key=f"borrower_{version}"
    )
    purpose = form_columns[0].text_input(
        "用途", value=draft.purpose if draft else "", key=f"purpose_{version}"
    )
    teacher = form_columns[1].text_input(
        "经手老师", value="陈佑楷", key=f"teacher_{version}"
    )
    has_due = st.checkbox(
        "已约定归还日",
        value=bool(draft and draft.due_date),
        key=f"has_due_{version}",
    )
    due = st.date_input(
        "约定归还日",
        value=(draft.due_date if draft and draft.due_date else duty_now.date()),
        disabled=not has_due,
        key=f"due_{version}",
    )
    time_columns = st.columns(2)
    borrow_date = time_columns[0].date_input(
        "借出日期（实际交付）", value=duty_now.date(), key=f"bdate_{version}"
    )
    borrow_time = time_columns[1].time_input(
        "借出时间", value=duty_now.time(), key=f"btime_{version}"
    )

    if st.button("确认借出", type="primary", key=f"submit_borrow_{version}"):
        if asset_no == "— 请选择 —":
            st.error("请先选择资产编号。")
        else:
            borrowed_at = datetime.combine(borrow_date, borrow_time)
            try:
                with SessionLocal() as session:
                    loan = borrow_equipment(
                        session,
                        asset_no=asset_no,
                        borrower=borrower,
                        purpose=purpose,
                        due_date=due if has_due else None,
                        borrowed_at=borrowed_at,
                        teacher=teacher,
                    )
                    view = loan_view(loan, borrowed_at)
            except ServiceError as exc:
                st.error(f"没有借出：{exc}")
            else:
                st.session_state.pop("borrow_draft", None)
                st.session_state["borrow_draft_version"] = version + 1
                flash(
                    "success",
                    f"已借出 {view['资产编号']}（{view['设备名称']}）给 {view['借用人']}，"
                    f"借出时间 {view['借出时间']}，约定归还日 {view['约定归还日']}。",
                )
                st.rerun()

# ── 办理归还 ──

with tab_return:
    with SessionLocal() as session:
        outstanding = list_outstanding(session, duty_now)
    st.subheader("核对实物后点收")
    st.caption("归还以点收签认为准：同学说还了、设备放在门口，都要核对编号后再点收。")
    frame(outstanding, "当前没有未收回的设备。")

    if outstanding:
        return_asset = st.selectbox(
            "要归还的设备",
            [row["资产编号"] for row in outstanding],
            format_func=lambda value: (
                f"{value} · {next(row['设备名称'] for row in outstanding if row['资产编号'] == value)}"
                f"（{next(row['借用人'] for row in outstanding if row['资产编号'] == value)} 借出）"
            ),
            key="return_asset",
        )
        selected = next(row for row in outstanding if row["资产编号"] == return_asset)
        st.write(
            f"借用人：{selected['借用人']}　用途：{selected['用途']}　"
            f"借出：{selected['借出时间']}　约定归还日：{selected['约定归还日']}"
        )

        text = st.text_area(
            "也可以贴一句原话核对编号（可选）",
            placeholder="例：谢佳宁说 LS-04 已经放回透明盒了",
            key="return_text",
        )
        if st.button("按原话核对编号"):
            try:
                draft = extract_return_draft(text, outstanding)
            except AIError as exc:
                st.error(f"识别失败：{exc}")
            else:
                for note in draft.notes:
                    st.caption(f"· {note}")
                if draft.asset_no and draft.asset_no in [row["资产编号"] for row in outstanding]:
                    st.session_state["return_asset"] = draft.asset_no
                    st.rerun()

        return_columns = st.columns(2)
        return_date = return_columns[0].date_input(
            "点收日期", value=duty_now.date(), key="return_date"
        )
        return_time = return_columns[1].time_input(
            "点收时间", value=duty_now.time(), key="return_time"
        )
        return_teacher = st.text_input("点收老师", value="陈佑楷", key="return_teacher")
        if st.button("确认点收", type="primary"):
            returned_at = datetime.combine(return_date, return_time)
            try:
                with SessionLocal() as session:
                    loan = return_equipment(
                        session,
                        asset_no=return_asset,
                        returned_at=returned_at,
                        teacher=return_teacher,
                    )
                    view = loan_view(loan, returned_at)
            except ServiceError as exc:
                st.error(f"没有点收：{exc}")
            else:
                flash(
                    "success",
                    f"已点收 {view['资产编号']}（{view['设备名称']}），"
                    f"点收时间 {view['点收时间']}。",
                )
                st.rerun()

# ── 设备与历史 ──

with tab_history:
    keyword = st.text_input("搜索资产编号 / 名称 / 型号 / 归位位置", key="history_keyword")
    with SessionLocal() as session:
        matches = list_equipment(session, keyword)
        if matches:
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "资产编号": row.asset_no,
                            "设备名称": row.name,
                            "型号": row.model,
                            "归位位置": row.home_location,
                            "当前状态": (
                                "在借"
                                if current_loan(session, row.asset_no) is not None
                                else "在柜"
                            ),
                        }
                        for row in matches
                    ]
                ),
                use_container_width=True,
                hide_index=True,
            )
        else:
            st.info("没有匹配的设备。")

    if matches:
        pick = st.selectbox(
            "查看某台设备的完整借还历史",
            [row.asset_no for row in matches],
            format_func=lambda value: asset_labels.get(value, value),
            key="history_asset",
        )
        with SessionLocal() as session:
            equipment = next(row for row in matches if row.asset_no == pick)
            st.write(
                f"**{equipment.asset_no} · {equipment.name} {equipment.model}**　"
                f"归位位置：{equipment.home_location}"
            )
            pending = current_loan(session, pick)
            if pending is not None:
                st.warning(
                    f"当前在借：{pending.borrower} 于 {format_dt(pending.borrowed_at)} 借出，"
                    f"约定归还日 {format_date(pending.due_date)}。"
                )
            frame(equipment_history(session, pick), "这台设备还没有借还记录。")
            st.caption("历史按借出时间排列；归位位置只是平时的存放处，不代表现在是否在柜。")

# ── 全部登记 ──

with tab_ledger:
    status_label = st.radio(
        "筛选", ["全部", "在借", "已归还"], horizontal=True, key="ledger_status"
    )
    keyword = st.text_input("按编号、借用人、用途筛选", key="ledger_keyword")
    status_map = {"全部": "all", "在借": "outstanding", "已归还": "returned"}
    with SessionLocal() as session:
        rows = list_loans(
            session,
            keyword=keyword,
            status=status_map[status_label],
            as_of=duty_now,
        )
    st.caption(f"共 {len(rows)} 条登记。")
    frame(rows, "没有符合条件的登记。")

# ── 数据导入 ──

with tab_import:
    st.subheader("从两份资料建账 / 更新账")
    st.caption(
        "设备台账按资产编号更新；借用登记簿按“登记页码行号”更新。"
        "重复导入同一份资料不会产生重复记录，但会以资料内容覆盖这些行；"
        "软件里新办的借还记录没有登记行号，不会被覆盖。"
    )
    if st.button("导入 data/reference 下的参考资料", type="primary"):
        try:
            with SessionLocal() as session:
                result = import_reference_dir(session, REFERENCE_DIR)
        except ServiceError as exc:
            st.error(f"导入失败：{exc}")
        else:
            flash(
                "success",
                f"导入完成：设备 {result.equipment_total} 台（新增 {result.equipment_created}，"
                f"更新 {result.equipment_updated}）；登记 {result.loans_total} 条"
                f"（新增 {result.loans_created}，更新 {result.loans_updated}），"
                f"其中在借 {result.outstanding} 台。",
            )
            st.rerun()

    with st.expander("改用其他资料（上传两个 CSV）"):
        equipment_file = st.file_uploader("设备台账.csv", type="csv")
        loan_file = st.file_uploader("借用登记簿.csv", type="csv")
        if st.button("导入上传的资料"):
            if not equipment_file or not loan_file:
                st.error("两个 CSV 都要上传。")
            else:
                upload_dir = DATA_DIR / "uploads"
                upload_dir.mkdir(parents=True, exist_ok=True)
                equipment_path = upload_dir / "设备台账.csv"
                loan_path = upload_dir / "借用登记簿.csv"
                equipment_path.write_bytes(equipment_file.getvalue())
                loan_path.write_bytes(loan_file.getvalue())
                try:
                    with SessionLocal() as session:
                        result = import_reference_data(
                            session, equipment_path, loan_path
                        )
                except ServiceError as exc:
                    st.error(f"导入失败：{exc}")
                else:
                    flash(
                        "success",
                        f"导入完成：设备 {result.equipment_total} 台，"
                        f"登记 {result.loans_total} 条，其中在借 {result.outstanding} 台。",
                    )
                    st.rerun()
