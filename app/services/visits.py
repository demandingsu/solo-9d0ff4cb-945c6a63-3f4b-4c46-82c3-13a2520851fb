"""入馆/离馆参观计时与补看凭据。

规则：
- 入馆、离馆都以服务端受理时刻记，客户端不能自带时间；
- 只认柜况台账：同一展柜在一段时间内**连续开放**、且柜账展品号**始终等于**
  参观人指定展品，这一段才计入可看时间；
- 取全部展柜里的最长一段（起止、柜号、时长）；
- 停柜/放行与离馆撞在同一时刻时，只认离馆办成前**已生效**的柜况，
  当时仍开放的算到离馆时刻；
- 达到约定连续分钟数 → 已兑现；否则发补看凭据；
- 离馆结论（含依据、凭据）固化；重复办理离馆原样返回，不重算。
"""
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..models import Cabinet, Visit
from . import ledger

STATE_OPEN = "open"
STATE_CLOSED = "closed"

_OUTCOME_FULFILLED = "fulfilled"
_OUTCOME_COMPENSATION = "compensation_issued"


def _get_visit(db: Session, visit_no: str) -> Visit:
    visit = db.execute(
        select(Visit).where(Visit.visit_no == visit_no)
    ).scalars().first()
    if visit is None:
        raise LookupError(f"参观号 {visit_no} 不存在")
    return visit


def _segments_for_cabinet(db: Session, cabinet_no: str, item_no: str, start, end) -> list[dict]:
    """某柜在 [start, end) 内、柜账为指定展品且连续开放的片段。

    只读取台账里已生效的柜况；离馆时刻同刻写入的停柜/放行不参与判定
    （若在离馆时仍开放，片段自然算到离馆时刻）。
    """
    base = ledger.latest_upto(db, cabinet_no, start)

    segments: list[dict] = []
    # 入馆时该柜可能尚无台账（之后才建柜）：此时视为未开放，只认入馆后新写入的柜况
    active_start = start if (base is not None and base.is_open and base.item_no == item_no) else None

    for change in ledger.between(db, cabinet_no, start, end):
        if change.effective_at <= start:
            # 正好落在入馆时刻的柜况已经体现在 base 里，避免重复切段
            continue
        if active_start is not None:
            segments.append(_segment(cabinet_no, active_start, change.effective_at))
            active_start = None
        if change.is_open and change.item_no == item_no:
            active_start = change.effective_at

    if active_start is not None:
        segments.append(_segment(cabinet_no, active_start, end))

    return _merge_adjacent(segments)


def _segment(cabinet_no: str, start, end) -> dict:
    return {
        "cabinet_no": cabinet_no,
        "start_at": start,
        "end_at": end,
        "duration_seconds": (end - start).total_seconds(),
    }


def _merge_adjacent(segments: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for seg in segments:
        if seg["duration_seconds"] <= 0:
            continue
        if merged and merged[-1]["cabinet_no"] == seg["cabinet_no"] \
                and merged[-1]["end_at"] == seg["start_at"]:
            merged[-1]["end_at"] = seg["end_at"]
            merged[-1]["duration_seconds"] = (
                merged[-1]["end_at"] - merged[-1]["start_at"]
            ).total_seconds()
        else:
            merged.append(seg)
    return merged


def _longest(segments: list[dict]) -> tuple[dict | None, float]:
    longest = None
    for seg in segments:
        if longest is None or seg["duration_seconds"] > longest["duration_seconds"]:
            longest = seg
        elif seg["duration_seconds"] == longest["duration_seconds"] \
                and (seg["start_at"], seg["cabinet_no"]) < (longest["start_at"], longest["cabinet_no"]):
            # 同时长取更早开始；再按柜号保证确定性
            longest = seg
    return longest, (longest["duration_seconds"] if longest else 0.0)


def _credential(visit: Visit, exit_at, longest: dict | None) -> str:
    """按固化内容生成补看凭据编号，重复办理不会变。"""
    seed = "|".join([
        visit.visit_no,
        clock.iso(exit_at),
        visit.item_no,
        f"{visit.required_minutes:g}",
        f"{longest['duration_seconds']:.3f}" if longest else "0",
        longest["cabinet_no"] if longest else "-",
    ])
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10].upper()
    return f"RECOMP-{visit.visit_no}-{digest}"


def _iso_segments(segments: list[dict]) -> list[dict]:
    return [
        {
            "cabinet_no": s["cabinet_no"],
            "start_at": clock.iso(s["start_at"]),
            "end_at": clock.iso(s["end_at"]),
            "duration_seconds": round(s["duration_seconds"], 3),
        }
        for s in segments
    ]


def _basis_text(item_no: str, longest: dict | None, required_seconds: float,
                fulfilled: bool) -> str:
    if longest is None:
        verdict = (f"参观期间，展品 {item_no} 从未在任一展柜连续开放，"
                   f"最长连续可看时长为 0 秒（约定 {required_seconds:g} 秒）")
    else:
        verdict = (f"参观期间，展品 {item_no} 在展柜 {longest['cabinet_no']} 连续开放的最长一段为 "
                   f"{clock.iso(longest['start_at'])} 至 {clock.iso(longest['end_at'])}，"
                   f"时长 {longest['duration_seconds']:g} 秒；约定 {required_seconds:g} 秒")
    if fulfilled:
        return verdict + "，已达到约定时长，记已兑现。"
    return verdict + "，未达约定时长，发放补看凭据。"


def _open_view(visit: Visit) -> dict:
    """入馆后、离馆前的进行中视图。"""
    return {
        "visit_no": visit.visit_no,
        "item_no": visit.item_no,
        "required_minutes": visit.required_minutes,
        "entry_at": clock.iso(visit.entry_at),
        "exit_at": None,
        "state": STATE_OPEN,
        "longest_segment": None,
        "segments": [],
        "longest_duration_seconds": None,
        "required_seconds": visit.required_minutes * 60.0,
        "fulfilled": None,
        "outcome": None,
        "compensation": None,
        "basis": "已入馆，尚未办理离馆；离馆时按柜况台账结算连续可看时间。",
        "basis_ledger": [],
        "replayed": False,
    }


def enter(db: Session, visit_no: str, item_no: str, required_minutes: float) -> dict:
    existing = db.execute(
        select(Visit).where(Visit.visit_no == visit_no)
    ).scalars().first()
    if existing is not None:
        if existing.exit_at is None:
            raise RuntimeError(f"参观号 {visit_no} 已入馆，尚未办理离馆")
        raise RuntimeError(f"参观号 {visit_no} 已办理离馆，不能重复入馆")

    visit = Visit(
        visit_no=visit_no,
        item_no=item_no,
        required_minutes=required_minutes,
        entry_at=clock.now_naive(),
    )
    db.add(visit)
    db.commit()
    db.refresh(visit)
    return _open_view(visit)


def exit_visit(db: Session, visit_no: str) -> dict:
    visit = _get_visit(db, visit_no)
    if visit.exit_at is not None and visit.result_json:
        # 重复办理离馆：原结论、依据、凭据原样返回
        replayed = json.loads(visit.result_json)
        replayed["replayed"] = True
        return replayed

    exit_at = clock.now_naive()
    entry_at = visit.entry_at
    if exit_at < entry_at:
        raise RuntimeError("离馆时刻早于入馆时刻，无法结算")

    cabinets = list(db.execute(select(Cabinet).order_by(Cabinet.cabinet_no)).scalars())
    segments: list[dict] = []
    for cab in cabinets:
        segments.extend(_segments_for_cabinet(db, cab.cabinet_no, visit.item_no, entry_at, exit_at))
    segments.sort(key=lambda s: (s["start_at"], s["cabinet_no"]))

    longest, longest_seconds = _longest(segments)
    required_seconds = visit.required_minutes * 60.0
    fulfilled = longest_seconds >= required_seconds

    outcome = _OUTCOME_FULFILLED if fulfilled else _OUTCOME_COMPENSATION
    compensation = None if fulfilled else _credential(visit, exit_at, longest)
    basis_text = _basis_text(visit.item_no, longest, required_seconds, fulfilled)

    snapshot = ledger.snapshot_before(db, exit_at)
    basis_ledger = [
        {
            "cabinet_no": row.cabinet_no,
            "effective_at": clock.iso(row.effective_at),
            "is_open": row.is_open,
            "item_no": row.item_no,
            "reason": row.reason,
        }
        for row in snapshot
    ]

    result = {
        "visit_no": visit.visit_no,
        "item_no": visit.item_no,
        "required_minutes": visit.required_minutes,
        "entry_at": clock.iso(entry_at),
        "exit_at": clock.iso(exit_at),
        "state": STATE_CLOSED,
        "longest_segment": _iso_segments([longest])[0] if longest else None,
        "segments": _iso_segments(segments),
        "longest_duration_seconds": round(longest_seconds, 3),
        "required_seconds": round(required_seconds, 3),
        "fulfilled": fulfilled,
        "outcome": outcome,
        "compensation": compensation,
        "basis": basis_text,
        "basis_ledger": basis_ledger,
        "replayed": False,
    }

    visit.exit_at = exit_at
    visit.result_json = json.dumps(result, ensure_ascii=False)
    visit.basis_json = json.dumps(basis_ledger, ensure_ascii=False)
    db.commit()
    return result


def get_visit(db: Session, visit_no: str) -> dict:
    """查询参观记录：已离馆返回固化结论（replayed=False），未离馆返回进行中视图。"""
    visit = _get_visit(db, visit_no)
    if visit.exit_at is not None and visit.result_json:
        return json.loads(visit.result_json)
    return _open_view(visit)