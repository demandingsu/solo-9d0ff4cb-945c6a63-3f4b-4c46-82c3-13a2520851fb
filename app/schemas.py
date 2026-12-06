"""Pydantic 请求/响应模型。"""
from datetime import datetime

from pydantic import BaseModel, Field


class StartRequest(BaseModel):
    cabinet_no: str = Field(..., examples=["CAB-001"])
    new_item_no: str = Field(..., examples=["ITEM-NEW-009"])


class RegisterRequest(BaseModel):
    job_id: str = Field(..., examples=["..."])
    physical_item_no: str = Field(..., examples=["ITEM-NEW-009"])


class JobEventOut(BaseModel):
    id: int
    event_type: str
    detail: str | None = None
    at: datetime

    model_config = {"from_attributes": True}


class JobOut(BaseModel):
    job_id: str
    cabinet_no: str
    new_item_no: str
    status: str
    is_terminal: bool
    device_generation: int
    # 馆员视角的下一步动作
    next_action: str
    # 卡点说明（含设备是否在线、回报是否迟到等）
    stuck_reason: str | None = None
    last_display: str | None = None
    last_report_generation: int | None = None
    device_online: bool | None = None
    events: list[JobEventOut] = []
    updated_at: datetime


class CabinetOut(BaseModel):
    cabinet_no: str
    current_item_no: str | None
    is_open: bool


class VisitEnterRequest(BaseModel):
    visit_no: str = Field(..., min_length=1, max_length=64, examples=["VISIT-0001"])
    item_no: str = Field(..., min_length=1, max_length=128, examples=["ITEM-OLD-001"])
    required_minutes: float = Field(
        ..., gt=0, le=24 * 60,
        description="约定的连续可看分钟数；达到即视为已兑现",
        examples=[30],
    )


class WatchSegmentOut(BaseModel):
    cabinet_no: str
    start_at: datetime
    end_at: datetime
    duration_seconds: float


class CabinetLedgerEntry(BaseModel):
    cabinet_no: str
    effective_at: str
    is_open: bool
    item_no: str | None = None
    reason: str


class VisitOut(BaseModel):
    visit_no: str
    item_no: str
    required_minutes: float
    entry_at: datetime
    exit_at: datetime | None = None
    # 入馆后尚未离馆时为 open，离馆后为 closed
    state: str
    # 最长一段连续可看时间；从未开放为 null，最长时长为 0
    longest_segment: WatchSegmentOut | None = None
    # 所有计入的连续片段，按开始先后排列
    segments: list[WatchSegmentOut] = []
    longest_duration_seconds: float | None = None
    required_seconds: float | None = None
    fulfilled: bool | None = None
    outcome: str | None = None
    # 未达约定时长时发放的补看凭据
    compensation: str | None = None
    basis: str | None = None
    # 离馆办理时依据的柜台台账快照（只含离馆前已生效的记录）
    basis_ledger: list[CabinetLedgerEntry] = []
    # 重复办理离馆时标记这是原结论
    replayed: bool = False


class CabinetStateChangeOut(BaseModel):
    cabinet_no: str
    effective_at: datetime
    is_open: bool
    item_no: str | None
    reason: str

    model_config = {"from_attributes": True}


class ClockOut(BaseModel):
    server_time: datetime
    offset_seconds: float


class DeviceOut(BaseModel):
    cabinet_no: str
    online: bool
    drop_receipts: bool
    sim_generation: int
    sim_display: str | None
    server_generation: int
    server_display: str | None
    pending_commands: int
    held_receipts: int


class HeldReceiptOut(BaseModel):
    id: int
    cabinet_no: str
    generation: int
    displayed_item: str | None
    created_at: datetime

    model_config = {"from_attributes": True}
