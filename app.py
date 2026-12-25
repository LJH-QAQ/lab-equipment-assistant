"""实训室设备借用与归还管理助手 —— NiceGUI 入口。

启动：python app.py   浏览器打开 http://localhost:8501

界面只做展示与交互；借还规则、导入、查询在 services.py，
自然语言整理在 ai.py，数据表在 database.py。
"""
from datetime import datetime
from pathlib import Path

import asyncio
from nicegui import ui

from ai import AIError, ai_available, extract_borrow_draft, extract_return_draft
from database import DATA_DIR, DB_PATH, SessionLocal, init_db
from schemas import BorrowDraft, ENGINE_AI
from services import (
    ServiceError,
    borrow_equipment,
    current_loan,
    equipment_history,
    format_dt,
    get_duty_now,
    get_handover_at,
    import_reference_data,
    import_reference_dir,
    list_equipment,
    list_last_returns,
    list_loans,
    list_outstanding,
    loan_view,
    outstanding_csv,
    parse_date,
    parse_dt,
    return_equipment,
    revert_return,
    set_duty_now,
    set_handover_at,
    summary,
)

REFERENCE_DIR = Path(__file__).resolve().parent / "data" / "reference"
init_db()

NAV = [
    ("overview", "交接概览", "space_dashboard"),
    ("borrow", "办理借出", "outbox"),
    ("return", "办理归还", "inbox"),
    ("history", "设备与历史", "history"),
    ("ledger", "全部登记", "table_rows"),
    ("clues", "资料线索", "sticky_note_2"),
    ("import", "数据导入", "upload_file"),
]

current: dict = {
    "page": "overview",
    "raw_text": "",
    "draft": None,
    "form": {},
    "return_form": {},
    "uploads": {},
    "history_keyword": "",
    "history_asset": "",
    "ledger_status": "all",
    "ledger_keyword": "",
}


# ── 数据 ──


def load_all():
    with SessionLocal() as session:
        duty = get_duty_now(session)
        kpi = summary(session, duty)
        outstanding = list_outstanding(session, duty)
        equipment = list(list_equipment(session))
        ledger = list_loans(session, status="all", as_of=duty)
    return duty, kpi, outstanding, equipment, ledger


def asset_options(equipment) -> dict:
    return {"": "— 请选择 —", **{
        item.asset_no: f"{item.asset_no} · {item.name} {item.model}" for item in equipment
    }}


def fresh_borrow_form(duty: datetime) -> dict:
    return {
        "asset_no": "",
        "borrower": "",
        "purpose": "",
        "has_due": False,
        "due": "",
        "date": duty.strftime("%Y-%m-%d"),
        "time": duty.strftime("%H:%M"),
        "teacher": "陈佑楷",
    }


def fresh_return_form(duty: datetime) -> dict:
    return {
        "asset_no": "",
        "date": duty.strftime("%Y-%m-%d"),
        "time": duty.strftime("%H:%M"),
        "teacher": "陈佑楷",
        "raw_text": "",
    }


def fill_borrow_form(draft: BorrowDraft, duty: datetime) -> dict:
    form = fresh_borrow_form(duty)
    form.update(
        asset_no=draft.asset_no or "",
        borrower=draft.borrower,
        purpose=draft.purpose,
        has_due=draft.due_date is not None,
        due=draft.due_date.isoformat() if draft.due_date else "",
    )
    return form


# ── 小组件 ──


def card_title(title: str, hint: str = "") -> None:
    with ui.row().classes("w-full items-baseline justify-between"):
        ui.label(title).classes("text-base font-semibold text-slate-800")
        if hint:
            ui.label(hint).classes("text-xs text-slate-500")


def kpi_card(title: str, value, hint: str, icon_name: str, tone: str) -> None:
    with ui.card().classes(
        "flex-1 min-w-[170px] p-5 gap-1 border border-white/70 shadow-sm bg-white/85 backdrop-blur"
    ):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(title).classes("text-xs text-slate-500 tracking-wide")
            ui.icon(icon_name, size="20px").classes(tone)
        ui.label(str(value)).classes("text-3xl font-semibold text-slate-900 leading-tight")
        ui.label(hint).classes("text-xs text-slate-400")


def banner(text: str, icon_name: str = "info", tone: str = "amber") -> None:
    palette = {
        "amber": "bg-amber-50/90 border-amber-200 text-amber-800",
        "red": "bg-red-50/90 border-red-200 text-red-700",
        "slate": "bg-white/80 border-slate-200 text-slate-600",
    }[tone]
    with ui.row().classes(f"w-full items-center gap-2 border {palette} px-4 py-3 rounded-xl"):
        ui.icon(icon_name, size="18px")
        ui.label(text).classes("text-sm")


def order_rows(rows: list[dict]) -> list[dict]:
    return [
        {
            "登记行": row["登记行"],
            "资产编号": row["资产编号"],
            "设备": f'{row["设备名称"]} {row["型号"]}',
            "借用人": row["借用人"],
            "用途": row["用途"],
            "借出时间": row["借出时间"],
            "约定归还日": row["约定归还日"],
            "点收时间": row["点收时间"],
            "状态": row["状态"],
            "逾期": f'{row["逾期天数"]} 天' if row["逾期天数"] else "—",
        }
        for row in rows
    ]


OUT_COLUMNS = [
    {"name": "资产编号", "label": "资产编号", "field": "资产编号", "align": "left"},
    {"name": "设备", "label": "设备", "field": "设备", "align": "left"},
    {"name": "借用人", "label": "借用人", "field": "借用人", "align": "left"},
    {"name": "借出时间", "label": "借出时间", "field": "借出时间", "align": "left"},
    {"name": "约定归还日", "label": "约定归还日", "field": "约定归还日", "align": "left"},
    {"name": "状态", "label": "状态", "field": "状态", "align": "center"},
    {"name": "逾期", "label": "逾期", "field": "逾期", "align": "center"},
]

LEDGER_COLUMNS = [
    {"name": "登记行", "label": "登记行", "field": "登记行", "align": "left"},
    {"name": "资产编号", "label": "资产编号", "field": "资产编号", "align": "left"},
    {"name": "借用人", "label": "借用人", "field": "借用人", "align": "left"},
    {"name": "用途", "label": "用途", "field": "用途", "align": "left"},
    {"name": "借出时间", "label": "借出时间", "field": "借出时间", "align": "left"},
    {"name": "约定归还日", "label": "约定归还日", "field": "约定归还日", "align": "left"},
    {"name": "点收时间", "label": "点收时间", "field": "点收时间", "align": "left"},
    {"name": "状态", "label": "状态", "field": "状态", "align": "center"},
]


def data_table(columns: list[dict], rows: list[dict], key: str) -> None:
    table = ui.table(columns=columns, rows=rows, row_key=key).props(
        "flat bordered dense wrap-cells"
    )
    table.classes("w-full bg-white")
    table.add_slot(
        "body-cell-状态",
        """
        <q-td :props="props">
          <q-badge :color="props.value === '在借' ? 'red-6' : 'green-7'" :label="props.value" />
        </q-td>
        """,
    )
    table.add_slot(
        "body-cell-逾期",
        """
        <q-td :props="props">
          <span :class="props.value === '—' ? 'text-slate-300' : 'text-red-600 font-medium'">
            {{ props.value }}
          </span>
        </q-td>
        """,
    )


# ── 页面 ──


def render_overview(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("交接概览").classes("text-xl font-semibold text-slate-900")
    ui.label(
        f"按 {format_dt(duty)} 的交接账办理 · 实际交付才算借出，实际点收才算归还"
    ).classes("text-sm text-slate-500 -mt-2")

    with ui.row().classes("w-full gap-4 flex-wrap"):
        kpi_card("设备总数", kpi["设备总数"], "台账在册", "inventory_2", "text-slate-400")
        kpi_card("在借", kpi["在借"], "未点收", "outbox", "text-red-500")
        kpi_card("逾期", kpi["逾期"], "约定日期已过", "schedule", "text-red-500")
        kpi_card("未约定归期", kpi["未约定归期"], "需当面确认", "help_outline", "text-amber-500")

    overdue = [row for row in outstanding if row["逾期天数"] > 0]
    if overdue:
        banner(
            "逾期：" + "；".join(
                f'{row["资产编号"]}（{row["借用人"]}，约定 {row["约定归还日"]}，'
                f'逾期 {row["逾期天数"]} 天）'
                for row in overdue
            ),
            "error_outline",
            "red",
        )

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("在借清单").classes("text-base font-semibold text-slate-800")
            with ui.row().classes("items-center gap-3"):
                ui.label(f"{len(outstanding)} 台在外 · 点收后从这里消失").classes(
                    "text-xs text-slate-500"
                )
                ui.button(
                    "导出交接单",
                    icon="file_download",
                    on_click=lambda: download_handover(duty, outstanding),
                ).props("flat dense no-caps color=slate-700")
        data_table(OUT_COLUMNS, order_rows(outstanding), "资产编号")


def render_borrow(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("办理借出").classes("text-xl font-semibold text-slate-900")
    ui.label("原话整理成草案 → 人工核对 → 确认借出").classes("text-sm text-slate-500 -mt-2")
    banner(
        "确认后才写入登记簿；整理失败不会落库，可改用手工填写。",
        "info",
        "slate",
    )

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        card_title("第一步：把同学的话整理成草案")
        ui.textarea(
            value=current["raw_text"],
            placeholder="例：周乐恒想借一块 ESP32，编号 DK-01，做串口调试，下周一还",
            on_change=lambda e: current.update(raw_text=e.value),
        ).props("outlined autogrow").classes("w-full")
        with ui.row().classes("w-full justify-end"):
            ui.button(
                "整理成草案",
                icon="auto_awesome",
                on_click=lambda: extract(current, duty, equipment),
            ).props("unelevated color=slate-900")

    draft: BorrowDraft | None = current["draft"]
    if draft is not None:
        with ui.card().classes(
            "w-full p-5 gap-2 border border-white/70 shadow-sm bg-white/85"
        ):
            with ui.row().classes("w-full items-center gap-2"):
                ui.label("草案").classes("text-sm font-semibold text-slate-700")
                ui.badge("模型整理" if draft.engine == ENGINE_AI else "离线规则").props(
                    "color=green-7" if draft.engine == ENGINE_AI else "color=amber-8 text-color=black"
                )
                ui.label(f'原话：{draft.raw_text}').classes("text-xs text-slate-400")
            for note in draft.notes:
                ui.label(f"· {note}").classes("text-xs text-slate-500")

    with ui.card().classes("w-full p-5 gap-4 border border-white/70 shadow-sm bg-white/85"):
        card_title("第二步：核对后借出")
        form = current["form"] or fresh_borrow_form(duty)
        current["form"] = form
        options = asset_options(equipment)
        if form.get("asset_no") not in options:
            form["asset_no"] = ""
        with ui.grid(columns=2).classes("w-full gap-4"):
            ui.select(
                options, value=form["asset_no"], label="资产编号",
                on_change=lambda e: form.update(asset_no=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "借用人（化名）", value=form["borrower"],
                on_change=lambda e: form.update(borrower=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "用途", value=form["purpose"],
                on_change=lambda e: form.update(purpose=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "经手老师", value=form["teacher"],
                on_change=lambda e: form.update(teacher=e.value or ""),
            ).props("outlined dense")
        with ui.row().classes("w-full items-center gap-4"):
            ui.checkbox(
                "已约定归还日", value=form["has_due"],
                on_change=lambda e: form.update(has_due=bool(e.value)),
            )
            ui.input(
                "约定归还日（YYYY-MM-DD）", value=form["due"],
                on_change=lambda e: form.update(due=e.value or ""),
            ).props("outlined dense").classes("w-64")
        with ui.grid(columns=2).classes("w-full gap-4"):
            ui.input(
                "交付日期（实际交付）", value=form["date"],
                on_change=lambda e: form.update(date=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "交付时间（HH:MM）", value=form["time"],
                on_change=lambda e: form.update(time=e.value or ""),
            ).props("outlined dense")
        with ui.row().classes("w-full justify-end"):
            ui.button(
                "确认借出", icon="check",
                on_click=lambda: submit_borrow(current, duty),
            ).props("unelevated color=amber-8 text-color=black")


def submit_revert(current: dict, duty: datetime) -> None:
    form = current["return_form"]
    loan_id = form.get("revert_id")
    if not loan_id:
        ui.notify("请选择一条已点收记录", type="warning")
        return
    try:
        with SessionLocal() as session:
            loan = revert_return(
                session,
                loan_id=int(loan_id),
                operator=form.get("revert_operator", ""),
                reason=form.get("revert_reason", ""),
            )
            asset_no = loan.equipment.asset_no
    except ServiceError as exc:
        ui.notify(str(exc), type="negative")
        return
    form["revert_id"] = None
    form["revert_operator"] = ""
    form["revert_reason"] = ""
    ui.notify(f"已撤销 {asset_no} 最近一次点收，设备回到在借", type="positive")
    content.refresh()


def render_return(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("办理归还").classes("text-xl font-semibold text-slate-900")
    ui.label("核对实物编号后点收，点收时间不得早于借出时间").classes(
        "text-sm text-slate-500 -mt-2"
    )
    banner("同学说还了、设备放在门口，都不改账；以点收签认为准。", "info", "slate")

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        card_title("待点收", f"{len(outstanding)} 台")
        data_table(OUT_COLUMNS, order_rows(outstanding), "资产编号")

    form = current["return_form"] or fresh_return_form(duty)
    current["return_form"] = form
    options = {
        row["资产编号"]: f'{row["资产编号"]} · {row["设备名称"]}（{row["借用人"]} 借出）'
        for row in outstanding
    }
    if form.get("asset_no") not in options:
        form["asset_no"] = next(iter(options), "")

    with ui.card().classes("w-full p-5 gap-4 border border-white/70 shadow-sm bg-white/85"):
        card_title("点收确认")
        ui.textarea(
            "也可以贴一句原话核对编号（可选）",
            value=form["raw_text"],
            placeholder="例：谢佳宁说 LS-04 已经放回透明盒了",
            on_change=lambda e: form.update(raw_text=e.value),
        ).props("outlined autogrow").classes("w-full")
        with ui.row().classes("w-full items-center gap-3"):
            ui.button(
                "按原话核对编号",
                icon="search",
                on_click=lambda: match_return(current, duty, outstanding),
            ).props("flat color=slate-700")
        with ui.grid(columns=2).classes("w-full gap-4"):
            ui.select(
                options, value=form["asset_no"], label="资产编号",
                on_change=lambda e: form.update(asset_no=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "点收老师", value=form["teacher"],
                on_change=lambda e: form.update(teacher=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "点收日期", value=form["date"],
                on_change=lambda e: form.update(date=e.value or ""),
            ).props("outlined dense")
            ui.input(
                "点收时间（HH:MM）", value=form["time"],
                on_change=lambda e: form.update(time=e.value or ""),
            ).props("outlined dense")
        with ui.row().classes("w-full justify-end"):
            ui.button(
                "确认点收", icon="task_alt",
                on_click=lambda: submit_return(current, duty),
            ).props("unelevated color=slate-900")

    with SessionLocal() as session:
        last_returns = list_last_returns(session)
    revert_options = {
        row["记录ID"]: f'{row["资产编号"]} · {row["借用人"]} · 点收 {row["点收时间"]}'
        for row in last_returns
    }
    if form.get("revert_id") not in revert_options:
        form["revert_id"] = next(iter(revert_options), None)
    with ui.card().classes(
        "w-full p-5 gap-3 border border-amber-200/70 shadow-sm bg-amber-50/80"
    ):
        card_title(
            "更正：撤销最近一次点收",
            "点收错设备时使用；只撤销该设备最近一次点收，并在备注里留下更正记录",
        )
        if not revert_options:
            ui.label("暂无可撤销的点收记录").classes("text-xs text-slate-500")
        else:
            with ui.grid(columns=3).classes("w-full gap-4"):
                ui.select(
                    revert_options, value=form.get("revert_id"), label="已点收记录",
                    on_change=lambda e: form.update(revert_id=e.value),
                ).props("outlined dense")
                ui.input(
                    "操作人", value=form.get("revert_operator", ""),
                    on_change=lambda e: form.update(revert_operator=e.value or ""),
                ).props("outlined dense")
                ui.input(
                    "更正原因", value=form.get("revert_reason", ""),
                    placeholder="例：点收了同型号的另一台",
                    on_change=lambda e: form.update(revert_reason=e.value or ""),
                ).props("outlined dense")
            with ui.row().classes("w-full justify-end"):
                ui.button(
                    "撤销点收", icon="undo",
                    on_click=lambda: submit_revert(current, duty),
                ).props("flat color=amber-9")


def render_history(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("设备与历史").classes("text-xl font-semibold text-slate-900")
    ui.label("资产编号认实物；归位位置不代表现在是否在柜").classes(
        "text-sm text-slate-500 -mt-2"
    )
    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        with ui.row().classes("w-full items-center gap-3"):
            ui.input(
                placeholder="搜资产编号 / 名称 / 型号 / 位置",
                value=current["history_keyword"],
                on_change=lambda e: current.update(history_keyword=e.value or ""),
            ).props("outlined dense clearable").classes("w-80")
            ui.button(
                "搜索", icon="search", on_click=lambda: content.refresh()
            ).props("flat color=slate-700")
            ui.badge(f"台账 {len(equipment)} 台").props("color=slate-6")

        keyword = (current["history_keyword"] or "").strip().upper()
        matches = [
            item for item in equipment
            if not keyword
            or keyword in item.asset_no.upper()
            or keyword in item.name
            or keyword in item.model.upper()
            or keyword in item.home_location
        ]
        data_table(
            [
                {"name": "资产编号", "label": "资产编号", "field": "资产编号", "align": "left"},
                {"name": "设备名称", "label": "设备名称", "field": "设备名称", "align": "left"},
                {"name": "型号", "label": "型号", "field": "型号", "align": "left"},
                {"name": "归位位置", "label": "归位位置", "field": "归位位置", "align": "left"},
            ],
            [
                {
                    "资产编号": item.asset_no,
                    "设备名称": item.name,
                    "型号": item.model,
                    "归位位置": item.home_location,
                }
                for item in matches
            ],
            "资产编号",
        )

    if not matches:
        ui.label("没有匹配的设备。").classes("text-sm text-slate-500")
        return

    pick_options = {item.asset_no: f"{item.asset_no} · {item.name}" for item in matches}
    if current["history_asset"] not in pick_options:
        current["history_asset"] = matches[0].asset_no
    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        ui.select(
            pick_options, value=current["history_asset"], label="查看设备完整借还历史",
            on_change=lambda e: (
                current.update(history_asset=e.value or ""),
                content.refresh(),
            ),
        ).props("outlined dense").classes("w-96")
        with SessionLocal() as session:
            history = equipment_history(session, current["history_asset"])
            pending = current_loan(session, current["history_asset"])
        if pending is not None:
            banner(
                f"当前在借：{pending.borrower} 于 {format_dt(pending.borrowed_at)} 借出，"
                f"约定归还日 "
                + (pending.due_date.strftime("%Y-%m-%d") if pending.due_date else "未约定"),
                "outbox",
                "amber",
            )
        data_table(LEDGER_COLUMNS, order_rows(history), "登记行")


def render_ledger(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("全部登记").classes("text-xl font-semibold text-slate-900")
    ui.label(f"共 {len(ledger)} 条 · 在借与已归还都保留").classes(
        "text-sm text-slate-500 -mt-2"
    )
    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        with ui.row().classes("w-full items-center gap-3"):
            ui.toggle(
                {"all": "全部", "outstanding": "在借", "returned": "已归还"},
                value=current["ledger_status"],
                on_change=lambda e: (
                    current.update(ledger_status=e.value or "all"),
                    content.refresh(),
                ),
            ).props("outline no-caps")
            ui.input(
                placeholder="按编号 / 借用人 / 用途筛选",
                value=current["ledger_keyword"],
                on_change=lambda e: current.update(ledger_keyword=e.value or ""),
            ).props("outlined dense clearable").classes("w-72")
            ui.button(
                "筛选", icon="filter_alt", on_click=lambda: content.refresh()
            ).props("flat color=slate-700")

        rows = ledger
        if current["ledger_status"] != "all":
            wanted = "在借" if current["ledger_status"] == "outstanding" else "已归还"
            rows = [row for row in rows if row["状态"] == wanted]
        keyword = (current["ledger_keyword"] or "").strip()
        if keyword:
            rows = [
                row for row in rows
                if any(keyword in str(value) for value in row.values())
            ]
        st_caption = f"当前 {len(rows)} 条"
        ui.label(st_caption).classes("text-xs text-slate-500")
        data_table(LEDGER_COLUMNS, order_rows(rows), "登记行")


def render_clues(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("资料线索").classes("text-xl font-semibold text-slate-900")
    ui.label("便笺和群聊只提供线索，不改变登记簿").classes("text-sm text-slate-500 -mt-2")
    banner(
        "群里的申请、声明和老师回复都不单独改账；借还以实际交付与点收签认为准。"
        "有疑问时回到「全部登记」核对。",
        "info",
        "slate",
    )
    with ui.row().classes("w-full gap-5 items-start flex-wrap"):
        for filename, icon_name in (
            ("交班便笺.txt", "sticky_note_2"),
            ("实训室群聊.txt", "forum"),
        ):
            path = REFERENCE_DIR / filename
            with ui.card().classes(
                "flex-1 min-w-[360px] p-5 gap-2 border border-white/70 shadow-sm bg-white/85"
            ):
                with ui.row().classes("items-center gap-2"):
                    ui.icon(icon_name, size="18px").classes("text-amber-500")
                    ui.label(filename).classes("text-sm font-semibold text-slate-700")
                if path.exists():
                    ui.label(path.read_text(encoding="utf-8-sig")).classes(
                        "text-xs text-slate-600 leading-relaxed"
                    ).style("white-space: pre-wrap")
                else:
                    ui.label("文件不存在，请检查 data/reference/").classes(
                        "text-xs text-slate-400"
                    )


def render_import(duty, kpi, outstanding, equipment, ledger) -> None:
    ui.label("数据导入").classes("text-xl font-semibold text-slate-900")
    ui.label("从两份资料建账 / 更新账").classes("text-sm text-slate-500 -mt-2")
    banner(
        "按资产编号、登记页码行号更新；重复导入不产生重复记录，"
        "软件里新办的借还没有登记行号，不会被覆盖。",
        "info",
        "slate",
    )

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        card_title("交接时点", "按交班便笺填写，用于逾期判断与顶栏显示")
        with SessionLocal() as session:
            handover = get_handover_at(session)
        with ui.row().classes("w-full items-center gap-3"):
            ui.input(
                "交接时点（YYYY-MM-DD HH:MM）",
                value=current.get("handover_input") or format_dt(handover),
                on_change=lambda e: current.update(handover_input=e.value),
            ).props("outlined dense").classes("w-72")
            ui.button(
                "保存交接时点", icon="schedule",
                on_click=lambda: save_handover(
                    current.get("handover_input") or format_dt(handover)
                ),
            ).props("flat color=slate-700")

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        card_title("使用 data/reference 下的参考资料")
        ui.label("设备台账.csv 与 借用登记簿.csv（UTF-8 带 BOM）").classes(
            "text-xs text-slate-500"
        )
        ui.button(
            "导入参考资料", icon="playlist_add",
            on_click=lambda: do_import_reference(),
        ).props("unelevated color=slate-900")

    with ui.card().classes("w-full p-5 gap-3 border border-white/70 shadow-sm bg-white/85"):
        card_title("改用其他资料（上传两个 CSV）")
        ui.upload(
            label="设备台账.csv",
            auto_upload=True,
            on_upload=lambda e: save_upload(e, "equipment"),
        ).props("accept=.csv flat bordered").classes("w-full")
        ui.upload(
            label="借用登记簿.csv",
            auto_upload=True,
            on_upload=lambda e: save_upload(e, "loans"),
        ).props("accept=.csv flat bordered").classes("w-full")
        ui.button(
            "导入上传的资料", icon="upload",
            on_click=lambda: do_import_upload(),
        ).props("unelevated color=amber-8 text-color=black")


# ── 动作 ──


async def extract(state: dict, duty: datetime, equipment) -> None:
    text = (state["raw_text"] or "").strip()
    if not text:
        ui.notify("请先输入要整理的原话", type="warning")
        return
    ui.notify("正在整理……", type="info")
    try:
        draft = await asyncio.to_thread(extract_borrow_draft, text, equipment, duty)
    except AIError as exc:
        state["draft"] = None
        ui.notify(f"整理失败：{exc}", type="negative")
        content.refresh()
        return
    state["draft"] = draft
    state["form"] = fill_borrow_form(draft, duty)
    if draft.engine == ENGINE_AI:
        ui.notify("模型整理完成，请核对后借出", type="positive")
    else:
        ui.notify("未使用模型：已按离线规则整理，请逐项核对", type="warning")
    content.refresh()


def submit_borrow(state: dict, duty: datetime) -> None:
    form = state["form"]
    try:
        borrowed_at = parse_dt(f'{form.get("date", "")} {form.get("time", "")}')
        due = None
        if form.get("has_due"):
            due = parse_date(form.get("due", ""))
            if due is None:
                raise ServiceError("勾选了已约定归还日，请填写日期")
        with SessionLocal() as session:
            loan = borrow_equipment(
                session,
                asset_no=form.get("asset_no", ""),
                borrower=form.get("borrower", ""),
                purpose=form.get("purpose", ""),
                due_date=due,
                borrowed_at=borrowed_at,
                teacher=form.get("teacher", ""),
            )
            view = loan_view(loan, borrowed_at)
    except ServiceError as exc:
        ui.notify(f"没有借出：{exc}", type="negative")
        return
    state["draft"] = None
    state["raw_text"] = ""
    state["form"] = fresh_borrow_form(duty)
    ui.notify(
        f'已借出 {view["资产编号"]} 给 {view["借用人"]}，约定归还日 {view["约定归还日"]}',
        type="positive",
    )
    content.refresh()


def match_return(state: dict, duty: datetime, outstanding) -> None:
    form = state["return_form"]
    try:
        draft = extract_return_draft(form.get("raw_text", ""), outstanding)
    except AIError as exc:
        ui.notify(f"识别失败：{exc}", type="negative")
        return
    for note in draft.notes:
        ui.notify(note, type="info")
    if draft.asset_no:
        form["asset_no"] = draft.asset_no
        content.refresh()


def submit_return(state: dict, duty: datetime) -> None:
    form = state["return_form"]
    try:
        returned_at = parse_dt(f'{form.get("date", "")} {form.get("time", "")}')
        with SessionLocal() as session:
            loan = return_equipment(
                session,
                asset_no=form.get("asset_no", ""),
                returned_at=returned_at,
                teacher=form.get("teacher", ""),
            )
            view = loan_view(loan, returned_at)
    except ServiceError as exc:
        ui.notify(f"没有点收：{exc}", type="negative")
        return
    state["return_form"] = fresh_return_form(duty)
    ui.notify(f'已点收 {view["资产编号"]}（{view["设备名称"]}）', type="positive")
    content.refresh()


def download_handover(duty: datetime, outstanding: list[dict]) -> None:
    content = outstanding_csv(outstanding, duty)
    ui.download(content.encode("utf-8"), f"交接单_{duty:%Y%m%d_%H%M}.csv")


def save_handover(value: str) -> None:
    try:
        moment = parse_dt(value)
    except ServiceError as exc:
        ui.notify(str(exc), type="negative")
        return
    with SessionLocal() as session:
        set_handover_at(session, moment)
        duty = get_duty_now(session)
    for key, text in (
        ("handover_label", f"交接时点 {format_dt(moment)}"),
        ("duty_label", f"值班 {format_dt(duty)}"),
    ):
        label = current.get(key)
        if label is not None:
            label.set_text(text)
    current["handover_input"] = format_dt(moment)
    ui.notify(f"交接时点已设为 {format_dt(moment)}", type="positive")
    content.refresh()


def do_import_reference() -> None:
    try:
        with SessionLocal() as session:
            result = import_reference_dir(session, REFERENCE_DIR)
    except ServiceError as exc:
        ui.notify(f"导入失败：{exc}", type="negative")
        return
    ui.notify(
        f"导入完成：设备 {result.equipment_total} 台，登记 {result.loans_total} 条，"
        f"在借 {result.outstanding} 台",
        type="positive",
    )
    content.refresh()


def save_upload(event, kind: str) -> None:
    upload_dir = DATA_DIR / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    path = upload_dir / event.name
    data = event.content.read() if hasattr(event.content, "read") else event.content
    path.write_bytes(data)
    current["uploads"][kind] = path
    ui.notify(f"已接收 {event.name}")


def do_import_upload() -> None:
    uploads = current["uploads"]
    if "equipment" not in uploads or "loans" not in uploads:
        ui.notify("两个 CSV 都要先上传", type="warning")
        return
    try:
        with SessionLocal() as session:
            result = import_reference_data(session, uploads["equipment"], uploads["loans"])
    except ServiceError as exc:
        ui.notify(f"导入失败：{exc}", type="negative")
        return
    ui.notify(
        f"导入完成：设备 {result.equipment_total} 台，登记 {result.loans_total} 条，"
        f"在借 {result.outstanding} 台",
        type="positive",
    )
    content.refresh()


RENDERERS = {
    "overview": render_overview,
    "borrow": render_borrow,
    "return": render_return,
    "history": render_history,
    "ledger": render_ledger,
    "clues": render_clues,
    "import": render_import,
}


@ui.refreshable
def content() -> None:
    duty, kpi, outstanding, equipment, ledger = load_all()
    if not current["form"]:
        current["form"] = fresh_borrow_form(duty)
    if not current["return_form"]:
        current["return_form"] = fresh_return_form(duty)
    with ui.column().classes("w-full max-w-[1100px] p-6 gap-5"):
        if kpi["设备总数"] == 0 and current["page"] != "import":
            with ui.card().classes(
                "w-full p-5 gap-2 border border-amber-200 shadow-sm bg-amber-50/90"
            ):
                ui.label("当前数据库还没有建账").classes("text-sm font-semibold text-amber-800")
                ui.label(
                    "请到「数据导入」导入 data/reference 下的两份 CSV，"
                    "或运行 scripts/prepare_data.py 后再启动。"
                ).classes("text-xs text-amber-700")
                ui.button(
                    "去数据导入", icon="upload_file", on_click=lambda: switch("import")
                ).props("flat no-caps color=amber-9")
        RENDERERS[current["page"]](duty, kpi, outstanding, equipment, ledger)


def switch(key: str) -> None:
    current["page"] = key
    content.refresh()


def apply_duty(value: str) -> None:
    try:
        moment = parse_dt(value)
    except ServiceError as exc:
        ui.notify(str(exc), type="negative")
        return
    with SessionLocal() as session:
        set_duty_now(session, moment)
    ui.notify(f"值班时间已设为 {format_dt(moment)}", type="positive")
    content.refresh()


@ui.page("/")
def index() -> None:
    ui.dark_mode(False)
    ui.add_head_html(
        """
        <style>
          body {
            background:
              radial-gradient(circle at 8% 4%, rgba(59, 130, 246, .16), transparent 34%),
              radial-gradient(circle at 94% 8%, rgba(16, 185, 129, .15), transparent 36%),
              radial-gradient(circle at 88% 92%, rgba(249, 115, 22, .13), transparent 38%),
              radial-gradient(circle at 4% 88%, rgba(74, 222, 128, .10), transparent 36%),
              linear-gradient(180deg, #f8fbff 0%, #ffffff 45%, #fbfdf8 100%);
            background-attachment: fixed;
            min-height: 100vh;
          }
          body::before {
            content: "";
            position: fixed;
            inset: 0;
            background-image: radial-gradient(rgba(30, 64, 120, .05) 1px, transparent 1px);
            background-size: 22px 22px;
            pointer-events: none;
            z-index: 0;
          }
          .q-page { background: transparent !important; }
          .nicegui-content {
            padding: 0 !important;
            margin: 0 !important;
            max-width: none !important;
            position: relative;
            z-index: 1;
          }
          .q-card { border-radius: 14px; }
          .brand-grad { background: linear-gradient(180deg, #0b1220 0%, #16233a 100%); }
          .topbar-grad {
            background: linear-gradient(
              120deg,
              rgba(37, 99, 235, .96),
              rgba(14, 165, 233, .92) 45%,
              rgba(16, 185, 129, .92)
            );
          }
          .q-table th { color: #64748b; font-weight: 600; font-size: 12px; }
          .q-table tbody td { font-size: 13px; color: #1e293b; }
        </style>
        """
    )

    duty, _, *_ = load_all()
    with SessionLocal() as session:
        handover = get_handover_at(session)

    with ui.row().classes("w-full no-wrap items-stretch").style(
        "margin:0; width:100%; min-height:100vh"
    ):
        with ui.column().classes("brand-grad text-slate-300 p-3 gap-1").style(
            "width:216px; min-width:216px; height:100vh; position:sticky; top:0"
        ):
            with ui.row().classes("items-center gap-2 px-2 pt-1 pb-3"):
                ui.icon("precision_manufacturing", size="22px").classes("text-amber-400")
                ui.label("值班台").classes("text-sm font-semibold text-white tracking-wide")
            for key, label, icon_name in NAV:
                active = current["page"] == key
                ui.button(
                    label, icon=icon_name, on_click=lambda k=key: switch(k)
                ).props("flat no-caps align=left").classes(
                    "w-full justify-start rounded-lg "
                    + (
                        "bg-white/10 text-amber-300 font-medium"
                        if active
                        else "text-slate-300"
                    )
                )
            ui.space()
            with ui.column().classes("w-full gap-2 px-1 pb-1"):
                ui.input(
                    "值班时间（YYYY-MM-DD HH:MM）",
                    value=duty.strftime("%Y-%m-%d %H:%M"),
                    on_change=lambda e: current.update(duty_input=e.value),
                ).props("outlined dense dark color=amber-8").classes("w-full text-xs")
                ui.button(
                    "应用值班时间",
                    icon="schedule",
                    on_click=lambda: apply_duty(
                        current.get("duty_input") or duty.strftime("%Y-%m-%d %H:%M")
                    ),
                ).props("flat no-caps color=amber-8").classes("w-full justify-start")
                ui.label(f"数据库：{DB_PATH.name}").classes("text-[11px] text-slate-500")
                ui.label(
                    "课程模型已配置" if ai_available() else "未配置模型：离线整理"
                ).classes(
                    "text-[11px] " + ("text-emerald-400" if ai_available() else "text-amber-400")
                )

        with ui.column().classes("flex-1 min-w-0").style("gap:0"):
            with ui.row().classes(
                "topbar-grad text-white px-6 h-14 items-center gap-3 shadow-lg w-full"
            ).style("flex:0 0 auto"):
                ui.icon("precision_manufacturing", size="24px").classes("text-amber-400")
                ui.label("实训室设备借用与归还").classes(
                    "text-base font-semibold tracking-wide text-white"
                )
                ui.badge("本地运行").props("color=amber-8 text-color=black")
                ui.space()
                current["duty_label"] = ui.label(
                    f"值班 {format_dt(duty)}"
                ).classes("text-xs text-white")
                current["handover_label"] = ui.label(
                    f"交接时点 {format_dt(handover)}"
                ).classes("text-[11px] text-white")
            content()


ui.run(port=8501, title="实训室设备借用与归还助手", reload=False, show=False)
