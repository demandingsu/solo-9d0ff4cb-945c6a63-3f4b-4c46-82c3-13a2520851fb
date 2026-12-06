"""前台参观办理 API：入馆登记、离馆结算、补看凭据，以及柜况台账/演示时钟。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..db import get_session
from ..models import CabinetStateChange
from ..schemas import (
    CabinetStateChangeOut,
    ClockOut,
    VisitEnterRequest,
    VisitOut,
)
from ..services import visits

router = APIRouter(prefix="/api", tags=["前台参观"])


@router.post("/visits/enter", response_model=VisitOut, status_code=201,
             summary="入馆登记：参观号、指定展品号、约定连续可看分钟数（服务端记时）")
def enter_visit(body: VisitEnterRequest, db: Session = Depends(get_session)):
    try:
        return visits.enter(db, body.visit_no, body.item_no, body.required_minutes)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/visits/{visit_no}/exit", response_model=VisitOut,
             summary="离馆办理：按柜况台账结算最长连续可看时长，达标兑现/否则发补看凭据")
def exit_visit(visit_no: str, db: Session = Depends(get_session)):
    try:
        return visits.exit_visit(db, visit_no)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/visits/{visit_no}", response_model=VisitOut,
            summary="查询参观记录（已离馆返回固化结论，重复办理依据不变）")
def get_visit(visit_no: str, db: Session = Depends(get_session)):
    try:
        return visits.get_visit(db, visit_no)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/cabinet-ledger", response_model=list[CabinetStateChangeOut],
            summary="柜况台账：每次停柜/放行及柜账展品号的生效时刻")
def cabinet_ledger(cabinet_no: str | None = None, db: Session = Depends(get_session)):
    stmt = select(CabinetStateChange)
    if cabinet_no:
        stmt = stmt.where(CabinetStateChange.cabinet_no == cabinet_no)
    stmt = stmt.order_by(CabinetStateChange.cabinet_no, CabinetStateChange.effective_at,
                         CabinetStateChange.id)
    return list(db.execute(stmt).scalars())


# ---------- 演示辅助：服务端时钟快进 ----------
class ClockAdvanceRequest(BaseModel):
    seconds: float = Field(..., gt=0, le=7 * 24 * 3600,
                           description="向前快进的秒数（只进不退）",
                           examples=[1800])


@router.post("/demo/clock/advance", response_model=ClockOut, tags=["演示辅助"],
             summary="演示用：把服务端办理时刻整体向前快进（不影响真实时间，不可回退）")
def advance_clock(body: ClockAdvanceRequest):
    clock.advance(body.seconds)
    return {"server_time": clock.now(), "offset_seconds": clock.offset_seconds()}


@router.get("/demo/clock", response_model=ClockOut, tags=["演示辅助"],
            summary="演示用：查看当前服务端办理时刻与累计快进偏移")
def read_clock():
    return {"server_time": clock.now(), "offset_seconds": clock.offset_seconds()}
