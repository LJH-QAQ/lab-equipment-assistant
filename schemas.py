"""结构化数据：AI 整理结果与页面展示用的 DTO，与界面解耦。"""
from datetime import date, datetime
from typing import Optional

from pydantic import BaseModel, Field

# 交接时点见 data/reference/交班便笺.txt：2026-12-18 17:00 周未 → 陈佑楷
HANDOVER_AT = datetime(2026, 12, 18, 17, 0)

ENGINE_AI = "ai"
ENGINE_OFFLINE = "offline"

MODE_BORROW = "borrow"
MODE_RETURN = "return"


class BorrowDraft(BaseModel):
    """自然语言整理出的借出草案：只用于核对，未点“确认借出”前不落库。"""

    asset_no: str = Field(default="", description="资产编号，必须能在台账中找到")
    borrower: str = Field(default="", description="借用人")
    purpose: str = Field(default="", description="用途")
    due_date: Optional[date] = Field(default=None, description="约定归还日；None 表示没有约定")
    raw_text: str = Field(default="", description="用户原话，留档便于复核")
    engine: str = Field(default=ENGINE_OFFLINE, description="ai 或 offline")
    notes: list[str] = Field(default_factory=list, description="需人工核对的疑点")


class ReturnDraft(BaseModel):
    """自然语言整理出的归还草案：仍需老师点收后才算归还。"""

    asset_no: str = Field(default="", description="资产编号")
    raw_text: str = Field(default="", description="用户原话")
    engine: str = Field(default=ENGINE_OFFLINE)
    notes: list[str] = Field(default_factory=list)
