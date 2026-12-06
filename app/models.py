"""ORM 模型：展柜、换展工单、设备、指令、事件、模拟器状态。"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    """模型默认时间：仍按服务端时钟取，便于测试/演示统一快进。"""
    from . import clock
    return clock.now()


class Cabinet(Base):
    __tablename__ = "cabinets"

    cabinet_no: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 当前上柜实物号；换展中（展柜未开放）时为 None
    current_item_no: Mapped[str | None] = mapped_column(String(128), nullable=True)
    is_open: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    jobs: Mapped[list["Job"]] = relationship(back_populates="cabinet")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    cabinet_no: Mapped[str] = mapped_column(ForeignKey("cabinets.cabinet_no"), index=True)
    new_item_no: Mapped[str] = mapped_column(String(128), nullable=False)
    # CLEARING / CLEARED / REJECTED / PUBLISHING / OPEN / ABORTED
    status: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    is_terminal: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 本工单预期设备达到的指令代号
    device_generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    cabinet: Mapped["Cabinet"] = relationship(back_populates="jobs")
    events: Mapped[list["JobEvent"]] = relationship(
        back_populates="job", order_by="JobEvent.id", cascade="all, delete-orphan"
    )


class JobEvent(Base):
    """工单流水：断线、卡步、迟到回报等都可在这里查到。"""

    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    job: Mapped["Job"] = relationship(back_populates="events")


class CabinetStateChange(Base):
    """柜况台账：某时刻起展柜是否开放、柜账登记的是哪件展品。

    参观计时只认这份台账：同一展柜连续开放、且柜账始终等于指定展品，
    才算一段“可看时间”。换展停柜与读回正确后放行都会追加一行。
    """

    __tablename__ = "cabinet_state_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cabinet_no: Mapped[str] = mapped_column(
        ForeignKey("cabinets.cabinet_no"), index=True, nullable=False
    )
    # 服务端受理时刻起生效
    effective_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False)
    item_no: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # seed / swap_start / swap_open 等，便于解释依据
    reason: Mapped[str] = mapped_column(String(32), nullable=False)


class Visit(Base):
    """一次入馆参观。

    入馆登记参观号、指定展品号和约定连续可看分钟数；离馆时算出最长一段
    连续可看时间并固化结论。重复离馆直接返回固化结果，不重算。
    """

    __tablename__ = "visits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    visit_no: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    item_no: Mapped[str] = mapped_column(String(128), nullable=False)
    required_minutes: Mapped[float] = mapped_column(Float, nullable=False)
    entry_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    exit_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 离馆时固化的完整结论（含依据与凭据），保证重复办理返回原样
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 离馆办理依据：截至离馆时刻的柜况台账快照（JSON）
    basis_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Device(Base):
    """服务端视角的电子纸标签（每个展柜一枚）。"""

    __tablename__ = "devices"

    cabinet_no: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 服务端已下发的最新指令代号
    generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 最近一次有效回报读到的显示内容；"" 表示空白
    displayed_item: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 最近一次回报携带的代号
    last_report_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class DeviceCommand(Base):
    """下发给电子纸的指令队列。"""

    __tablename__ = "device_commands"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cabinet_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    # clear / publish
    command: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # pending / delivered
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class SimDevice(Base):
    """模拟器私有状态：真实电子纸“当前显示”、在线状态、丢回执开关。"""

    __tablename__ = "sim_devices"

    cabinet_no: Mapped[str] = mapped_column(String(64), primary_key=True)
    online: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    drop_receipts: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sim_generation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sim_display: Mapped[str | None] = mapped_column(String(128), nullable=True)


class SimHeldReceipt(Base):
    """被“丢掉”的回执先存这里，可稍后补发，用来制造迟到的旧回报。"""

    __tablename__ = "sim_held_receipts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    cabinet_no: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    displayed_item: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
