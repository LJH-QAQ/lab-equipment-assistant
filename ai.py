"""自然语言整理：把老师或同学的原话整理成待核对的借用草案。

规则：
- 有课程模型配置时优先调用模型，要求只返回 JSON；
- 没有配置时用离线规则替身，只用于验证工程逻辑，结果必须人工核对；
- 模型调用或解析失败不会伪造成功，会明确降级为离线草案并说明原因。
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from schemas import BorrowDraft, ENGINE_AI, ENGINE_OFFLINE, ReturnDraft

load_dotenv(Path(__file__).with_name(".env"), override=False)

WEEKDAY_MAP = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}
ASSET_NO_RE = re.compile(r"\b([A-Za-z]{2})\s*[-－—]\s*(\d{2})\b")


class AIError(Exception):
    """模型调用或结果解析失败；界面据此提示，不能当作整理成功。"""


def ai_config() -> tuple[str, str, str]:
    values = [
        os.getenv("COURSE_" + name, "").strip()
        for name in ("BASE_URL", "API_KEY", "MODEL")
    ]
    return values[0], values[1], values[2]


def ai_available() -> bool:
    base_url, api_key, model = ai_config()
    return base_url.startswith("https://") and bool(api_key) and bool(model)


def _chat(messages: list[dict], timeout: int = 60) -> str:
    base_url, api_key, model = ai_config()
    if not ai_available():
        raise AIError("本机未配置 COURSE_BASE_URL / COURSE_API_KEY / COURSE_MODEL")
    body = {"model": model, "messages": messages, "temperature": 0}
    request = Request(
        base_url.rstrip("/") + "/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
        return payload["choices"][0]["message"]["content"]
    except (URLError, OSError, KeyError, ValueError, IndexError, TypeError) as exc:
        raise AIError("模型调用未完成，请检查本地配置与网络") from exc


def _extract_json(text: str) -> dict:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise AIError("模型返回的内容里没有 JSON 结构")
    try:
        data = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise AIError("模型返回的 JSON 无法解析") from exc
    if not isinstance(data, dict):
        raise AIError("模型返回的 JSON 不是对象")
    return data


def _equipment_lines(equipment_rows: list) -> str:
    return "\n".join(
        f"{row.asset_no} | {row.name} | {row.model}" for row in equipment_rows
    )


# ── 借出草案 ──


def extract_borrow_draft(
    text: str, equipment_rows: list, duty_now: datetime
) -> BorrowDraft:
    text = (text or "").strip()
    if not text:
        raise AIError("请先输入要整理的原话")
    if not ai_available():
        return _offline_borrow(
            text, equipment_rows, duty_now, reason="本机未配置课程 API，未调用模型"
        )
    messages = [
        {
            "role": "system",
            "content": (
                "你是实训室设备借用登记助手。根据原话整理一条借出草案，"
                "只输出一个 JSON 对象，不要解释。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"当前值班时间：{duty_now.strftime('%Y-%m-%d %H:%M')}"
                f"（周{'一二三四五六日'[duty_now.weekday()]}）\n"
                f"设备台账（资产编号 | 设备名称 | 型号）：\n{_equipment_lines(equipment_rows)}\n\n"
                f"原话：{text}\n\n"
                "输出字段：asset_no（只能取台账里的资产编号；原话没给出确定编号就留空）、"
                "borrower（借用人）、purpose（用途）、due_date（约定归还日，YYYY-MM-DD；"
                "按当前值班时间换算“明天”“下周一”等说法；没有约定留空）、"
                "notes（不确定或需要老师核对的事项，字符串数组）。"
            ),
        },
    ]
    try:
        data = _extract_json(_chat(messages))
    except AIError as exc:
        return _offline_borrow(
            text, equipment_rows, duty_now, reason=f"模型整理失败（{exc}），已改用离线规则"
        )

    notes = [
        str(item).strip() for item in (data.get("notes") or []) if str(item).strip()
    ]
    draft = BorrowDraft(
        asset_no=str(data.get("asset_no") or "").strip().upper(),
        borrower=str(data.get("borrower") or "").strip(),
        purpose=str(data.get("purpose") or "").strip(),
        due_date=_parse_due(data.get("due_date"), notes),
        raw_text=text,
        engine=ENGINE_AI,
        notes=notes,
    )
    _check_draft(draft, equipment_rows)
    return draft


def _parse_due(value, notes: list[str]) -> Optional[date]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        notes.append(f"约定归还日无法识别（{text}），请手工确认")
        return None


def _check_draft(draft: BorrowDraft, equipment_rows: list) -> None:
    known = {row.asset_no: row for row in equipment_rows}
    if not draft.asset_no:
        draft.notes.append("尚未确定资产编号，请按台账选择；只写型号不能直接借出")
    elif draft.asset_no not in known:
        draft.notes.append(f"{draft.asset_no} 不在设备台账里，请核对贴纸编号")
    if not draft.borrower:
        draft.notes.append("原话没有明确借用人，请补充")
    if not draft.due_date:
        draft.notes.append("原话没有明确约定归期，按“未约定”办理，也可手工填写")


def _offline_borrow(
    text: str, equipment_rows: list, duty_now: datetime, reason: str
) -> BorrowDraft:
    notes = [f"{reason}；以下为规则提取，请逐项核对"]
    asset_no, asset_note = _offline_asset_no(text, equipment_rows)
    if asset_note:
        notes.append(asset_note)
    due, due_note = _offline_due_date(text, duty_now)
    if due_note:
        notes.append(due_note)
    borrower = _offline_borrower(text)
    purpose = _offline_purpose(text)
    if not borrower:
        notes.append("没有识别出借用人，请手工填写")
    if not purpose:
        notes.append("没有识别出用途，请手工补充")
    draft = BorrowDraft(
        asset_no=asset_no,
        borrower=borrower,
        purpose=purpose,
        due_date=due,
        raw_text=text,
        engine=ENGINE_OFFLINE,
        notes=notes,
    )
    return draft


def _offline_asset_no(text: str, equipment_rows: list) -> tuple[str, str]:
    known = {row.asset_no: row for row in equipment_rows}
    matched = ASSET_NO_RE.search(text)
    if matched:
        asset_no = f"{matched.group(1).upper()}-{matched.group(2)}"
        if asset_no in known:
            return asset_no, ""
        return asset_no, f"{asset_no} 不在设备台账里，请核对贴纸编号"

    hits = [row for row in equipment_rows if _mentions(text, row)]
    if len(hits) == 1:
        return hits[0].asset_no, f"按名称或型号匹配到 {hits[0].asset_no}，请核对实物"
    if len(hits) > 1:
        options = "、".join(row.asset_no for row in hits[:8])
        return "", f"原话只提到型号或名称，对应多件设备（{options} 等），请指定资产编号"
    return "", "没有识别出资产编号，请按台账选择"


def _mentions(text: str, equipment) -> bool:
    tokens = {equipment.name, equipment.model}
    tokens.add(equipment.model.split()[0] if equipment.model else "")
    tokens.add(equipment.model.split("-")[0] if equipment.model else "")
    upper_text = text.upper()
    return any(token and token.upper() in upper_text for token in tokens if token)


def _offline_borrower(text: str) -> str:
    patterns = (
        r"借用人[:：]\s*([\u4e00-\u9fa5]{2,4})",
        r"(?:帮|替)\s*([\u4e00-\u9fa5]{2,4})\s*(?:借|领|拿)",
        r"([\u4e00-\u9fa5]{2,4})\s*(?:想|要|来|申请|说)\s*(?:借|领|拿)",
        r"([\u4e00-\u9fa5]{2,4})\s*要借",
    )
    for pattern in patterns:
        matched = re.search(pattern, text)
        if matched:
            return matched.group(1)
    return ""


def _offline_purpose(text: str) -> str:
    matched = re.search(r"用途[:：]\s*([^\s，。；、]+)", text)
    if matched:
        return matched.group(1)
    matched = re.search(r"(?:用来|拿去做|去做|做)([\u4e00-\u9fa5A-Za-z0-9]{2,10})", text)
    if matched:
        return matched.group(1)
    return ""


def _offline_due_date(text: str, duty_now: datetime) -> tuple[Optional[date], str]:
    base = duty_now.date()

    if re.search(r"(没定|未定|还没说|不确定|等通知|待定|没说|还没约)", text):
        return None, "原话表示归期未定，按“未约定”办理"

    matched = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if matched:
        try:
            return date(int(matched.group(1)), int(matched.group(2)), int(matched.group(3))), ""
        except ValueError:
            return None, "识别到的日期不合法，请手工确认"

    matched = re.search(r"(\d{1,2})月(\d{1,2})[日号]", text)
    if matched:
        try:
            due = date(base.year, int(matched.group(1)), int(matched.group(2)))
        except ValueError:
            return None, "识别到的日期不合法，请手工确认"
        if due < base:
            due = due.replace(year=base.year + 1)
        return due, ""

    relative = {"今天": 0, "明天": 1, "后天": 2, "大后天": 3}
    for word, offset in relative.items():
        if word in text:
            return base + timedelta(days=offset), ""

    matched = re.search(r"下(?:个)?(?:周|星期)([一二三四五六日天])", text)
    if matched:
        monday = base - timedelta(days=base.weekday())
        return monday + timedelta(days=7 + WEEKDAY_MAP[matched.group(1)]), ""

    matched = re.search(r"(?:这|本)?(?:周|星期)([一二三四五六日天])", text)
    if matched:
        monday = base - timedelta(days=base.weekday())
        due = monday + timedelta(days=WEEKDAY_MAP[matched.group(1)])
        if due < base:
            due += timedelta(days=7)
        return due, ""

    return None, "没有识别出约定归期，按“未约定”办理"


# ── 归还草案 ──


def extract_return_draft(text: str, outstanding_rows: list[dict]) -> ReturnDraft:
    """归还只识别设备，不猜“是否已经还了”；是否点收仍由老师确认。"""
    text = (text or "").strip()
    if not text:
        raise AIError("请先输入要整理的原话")
    notes: list[str] = ["归还识别未调用模型，按在借清单匹配，请核对实物后点收"]
    asset_no = ""
    matched = ASSET_NO_RE.search(text)
    if matched:
        asset_no = f"{matched.group(1).upper()}-{matched.group(2)}"
        if not any(row["资产编号"] == asset_no for row in outstanding_rows):
            notes.append(f"{asset_no} 当前不在在借清单里，不能办理归还")
    else:
        hits = [
            row
            for row in outstanding_rows
            if row["资产编号"] in text.upper()
            or row["设备名称"] in text
            or (row["型号"] and row["型号"].split()[0].upper() in text.upper())
        ]
        if len(hits) == 1:
            asset_no = hits[0]["资产编号"]
            notes.append(f"按名称或型号匹配到在借的 {asset_no}，请核对实物")
        elif len(hits) > 1:
            notes.append("原话对应多件在借设备，请按编号选择")
        else:
            notes.append("没有识别出在借设备，请按在借清单选择")
    return ReturnDraft(asset_no=asset_no, raw_text=text, engine=ENGINE_OFFLINE, notes=notes)
