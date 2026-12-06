"""柜况台账：展柜每次“停柜/放行 + 柜账展品号”变化都记一行。

换展和参观都按服务端办理时刻记账。参观侧只读台账，不直接看当前状态，
这样离馆与停柜/放行同时发生时，也有明确的时间先后可依据。
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import Cabinet, CabinetStateChange


def record(db: Session, cabinet_no: str, is_open: bool, item_no: str | None, reason: str,
           effective_at=None) -> CabinetStateChange:
    """追加一条柜况记录；effective_at 缺省为服务端当前时刻。"""
    at = clock.as_naive_utc(effective_at) if effective_at is not None else clock.now_naive()
    row = CabinetStateChange(
        cabinet_no=cabinet_no,
        effective_at=at,
        is_open=bool(is_open),
        item_no=item_no,
        reason=reason,
    )
    db.add(row)
    db.flush()
    return row


def latest_upto(db: Session, cabinet_no: str, at) -> CabinetStateChange | None:
    """截至某时刻（含）已生效的最近一条柜况；同一时刻后面写入的优先。"""
    at = clock.as_naive_utc(at)
    stmt = (
        select(CabinetStateChange)
        .where(CabinetStateChange.cabinet_no == cabinet_no,
               CabinetStateChange.effective_at <= at)
        .order_by(CabinetStateChange.effective_at.desc(), CabinetStateChange.id.desc())
    )
    return db.execute(stmt).scalars().first()


def between(db: Session, cabinet_no: str, start_at, end_at) -> list[CabinetStateChange]:
    """[start_at, end_at) 内生效的变化，按生效时刻、写入先后排列。"""
    lo = clock.as_naive_utc(start_at)
    hi = clock.as_naive_utc(end_at)
    stmt = (
        select(CabinetStateChange)
        .where(CabinetStateChange.cabinet_no == cabinet_no,
               CabinetStateChange.effective_at >= lo,
               CabinetStateChange.effective_at < hi)
        .order_by(CabinetStateChange.effective_at, CabinetStateChange.id)
    )
    return list(db.execute(stmt).scalars())


def snapshot_before(db: Session, at) -> list[CabinetStateChange]:
    """严格早于某时刻生效的全部柜况记录，作为离馆结论的时间依据。

    与离馆同刻写入的停柜/放行尚未在办理前生效，不计入依据。
    """
    hi = clock.as_naive_utc(at)
    stmt = (
        select(CabinetStateChange)
        .where(CabinetStateChange.effective_at < hi)
        .order_by(CabinetStateChange.cabinet_no, CabinetStateChange.effective_at,
                  CabinetStateChange.id)
    )
    return list(db.execute(stmt).scalars())


def ensure_initial(db: Session, cabinet: Cabinet) -> CabinetStateChange:
    """已有展柜但台账为空时，按其当前状态补一条基线记录。

    旧库升级时把基线回填到展柜创建时刻，此后可正常参与参观结算。
    """
    existing = db.execute(
        select(CabinetStateChange).where(CabinetStateChange.cabinet_no == cabinet.cabinet_no)
    ).scalars().first()
    if existing is not None:
        return existing
    return record(db, cabinet.cabinet_no, cabinet.is_open, cabinet.current_item_no,
                  "baseline", effective_at=cabinet.created_at or clock.now_naive())
