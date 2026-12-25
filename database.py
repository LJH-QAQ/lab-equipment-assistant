"""数据库层：纯 SQLAlchemy，不绑定任何 Web 框架。

本地开发默认 data/lab_dev.db（练习库）；交付库通过环境变量 LAB_DB_PATH
指向 data/lab.db，两者互不影响。运行数据库不进 Git。
"""
import os
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

load_dotenv(Path(__file__).with_name(".env"), override=False)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.environ.get("LAB_DB_PATH", "").strip() or DATA_DIR / "lab_dev.db")
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip() or f"sqlite:///{DB_PATH}"

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    pool_pre_ping=True,
    echo=False,
)

# expire_on_commit=False：页面里常见“在 with Session 内查询，出了 with 再读属性”，
# 默认行为会抛 DetachedInstanceError。会话短命，保留已读属性不会造成脏数据。
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
    bind=engine,
)

Base = declarative_base()


class Equipment(Base):
    """设备台账：资产编号认实物，型号可重复，归位位置不代表当前在柜。"""

    __tablename__ = "equipment"

    id = Column(Integer, primary_key=True, index=True)
    asset_no = Column(String(32), unique=True, nullable=False, index=True, comment="资产编号")
    name = Column(String(64), nullable=False, default="", comment="设备名称")
    model = Column(String(128), nullable=False, default="", comment="型号或套件标识")
    home_location = Column(String(64), nullable=False, default="", comment="归位位置")
    created_at = Column(DateTime, default=datetime.now, comment="建档时间")

    loans = relationship("Loan", back_populates="equipment", order_by="Loan.id")


class Loan(Base):
    """借用登记：一笔借出，点收栏为空表示尚未确认收回。"""

    __tablename__ = "loans"

    id = Column(Integer, primary_key=True, index=True)
    equipment_id = Column(
        Integer, ForeignKey("equipment.id"), nullable=False, index=True, comment="设备主键"
    )
    register_ref = Column(
        String(16), unique=True, nullable=True, index=True, comment="登记簿页码行号，如 02-04"
    )
    borrower = Column(String(64), nullable=False, comment="借用人（化名）")
    purpose = Column(String(255), nullable=False, default="", comment="用途")
    borrowed_at = Column(DateTime, nullable=False, comment="借出签认时间（实际交付时间）")
    borrowed_by_teacher = Column(String(64), nullable=False, default="", comment="经手老师")
    due_date = Column(Date, nullable=True, comment="约定归还日；为空表示没有约定")
    returned_at = Column(DateTime, nullable=True, comment="点收签认时间；为空表示未收回")
    returned_by_teacher = Column(String(64), nullable=False, default="", comment="点收老师")
    note = Column(Text, nullable=False, default="", comment="备注")
    created_at = Column(DateTime, default=datetime.now, comment="写入时间")

    equipment = relationship("Equipment", back_populates="loans")


class Setting(Base):
    """单值配置：值班交接时点、当前值班时间等。"""

    __tablename__ = "settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=False, default="")


def init_db() -> None:
    """建表；重复调用无副作用。"""
    Base.metadata.create_all(bind=engine)
