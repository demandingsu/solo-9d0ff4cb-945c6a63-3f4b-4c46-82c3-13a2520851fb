"""前台参观计时、补看凭据、重复离馆与“停柜/离馆同刻”规则的自测。"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app import clock, db as db_module
from app.models import Cabinet, CabinetStateChange, Device
from app.services import ledger, simulator

TOL = 5.0  # 真实调用之间存在毫秒级间隔，断言留 5 秒余量


def make_cabinet(cabinet_no: str, item_no: str, is_open: bool = True) -> None:
    """建一个专用展柜，并写入与当前状态一致的柜况基线。"""
    db = db_module.SessionLocal()
    at = clock.now_naive()
    db.add(Cabinet(cabinet_no=cabinet_no, current_item_no=item_no if is_open else None,
                   is_open=is_open, created_at=at))
    db.add(Device(cabinet_no=cabinet_no, generation=0, displayed_item=item_no if is_open else ""))
    simulator.ensure_sim_device(db, cabinet_no)
    db.flush()
    ledger.record(db, cabinet_no, is_open=is_open,
                  item_no=item_no if is_open else None, reason="seed", effective_at=at)
    db.commit()
    db.close()


def enter(client, visit_no, item_no, minutes):
    r = client.post("/api/visits/enter", json={
        "visit_no": visit_no, "item_no": item_no, "required_minutes": minutes})
    assert r.status_code == 201, r.text
    return r.json()


def exit_visit(client, visit_no):
    r = client.post(f"/api/visits/{visit_no}/exit")
    assert r.status_code == 200, r.text
    return r.json()


def advance(client, seconds):
    r = client.post("/api/demo/clock/advance", json={"seconds": seconds})
    assert r.status_code == 200, r.text
    return r.json()


def add_state_change(cabinet_no: str, at: datetime, is_open: bool, item_no, reason: str) -> None:
    db = db_module.SessionLocal()
    db.add(CabinetStateChange(cabinet_no=cabinet_no, effective_at=at.replace(tzinfo=None),
                              is_open=is_open, item_no=item_no, reason=reason))
    db.commit()
    db.close()


def test_same_item_across_two_cabinets_takes_longest(client):
    make_cabinet("VIS-H1", "ITEM-SHARED")
    make_cabinet("VIS-H2", "ITEM-SHARED")
    enter(client, "V-9", "ITEM-SHARED", 10)
    advance(client, 900)
    out = exit_visit(client, "V-9")
    assert out["fulfilled"] is True
    # 两台同展品的柜子都开放，取最长一段；相同时长取更早开始（V-H1 先建）
    assert len(out["segments"]) == 2
    assert out["longest_segment"]["cabinet_no"] == "VIS-H1"
    assert out["longest_duration_seconds"] <= 900 + TOL


def test_open_and_close_away_from_entry_only_counts_intersection(client):
    # 展柜在入馆前已停用，入馆后中途才放行、随即又停用
    make_cabinet("VIS-I", "ITEM-VIS-I", is_open=False)
    enter(client, "V-10", "ITEM-VIS-I", 10)
    advance(client, 120)
    add_state_change("VIS-I", clock.now() + timedelta(seconds=1), True, "ITEM-VIS-I", "reopen")
    advance(client, 180)
    add_state_change("VIS-I", clock.now() + timedelta(seconds=1), False, None, "reclose")
    advance(client, 300)
    out = exit_visit(client, "V-10")
    # 只有中间约 3 分钟在可看状态，入馆前/离馆后的都不算
    assert out["longest_duration_seconds"] <= 180 + TOL
    assert out["longest_duration_seconds"] >= 180 - TOL
    assert out["fulfilled"] is False
    assert out["compensation"] is not None


def test_open_whole_visit_fulfilled(client):
    make_cabinet("VIS-A", "ITEM-VIS-A")
    enter(client, "V-1", "ITEM-VIS-A", 10)
    advance(client, 900)
    out = exit_visit(client, "V-1")
    assert out["fulfilled"] is True
    assert out["outcome"] == "fulfilled"
    assert out["compensation"] is None
    assert out["longest_segment"]["cabinet_no"] == "VIS-A"
    assert out["longest_duration_seconds"] >= 900 - TOL
    assert out["longest_duration_seconds"] <= 900 + TOL
    # 起止恰好是入馆/离馆服务端时刻
    assert out["longest_segment"]["start_at"] == out["entry_at"]
    assert out["longest_segment"]["end_at"] == out["exit_at"]


def test_short_visit_gets_compensation_and_repeat_exit_replays(client):
    make_cabinet("VIS-B", "ITEM-VIS-B")
    enter(client, "V-2", "ITEM-VIS-B", 30)  # 约定 1800 秒
    advance(client, 600)
    first = exit_visit(client, "V-2")
    assert first["fulfilled"] is False
    assert first["outcome"] == "compensation_issued"
    assert first["compensation"].startswith("RECOMP-V-2-")
    assert first["longest_duration_seconds"] <= 600 + TOL
    assert "未达约定时长" in first["basis"]
    assert first["basis_ledger"]  # 离馆依据：柜台台账快照

    # 再走 10 分钟也不重算：重复离馆原样返回原结论/依据/凭据
    advance(client, 600)
    second = exit_visit(client, "V-2")
    assert second["replayed"] is True
    assert second["compensation"] == first["compensation"]
    assert second["exit_at"] == first["exit_at"]
    assert second["longest_duration_seconds"] == first["longest_duration_seconds"]
    assert second["basis"] == first["basis"]
    assert second["basis_ledger"] == first["basis_ledger"]

    got = client.get("/api/visits/V-2")
    assert got.status_code == 200
    assert got.json()["compensation"] == first["compensation"]
    assert got.json()["replayed"] is False


def test_item_never_open_records_zero(client):
    enter(client, "V-3", "ITEM-VIS-NEVER", 5)
    advance(client, 120)
    out = exit_visit(client, "V-3")
    assert out["longest_segment"] is None
    assert out["longest_duration_seconds"] == 0
    assert out["segments"] == []
    assert out["fulfilled"] is False
    assert out["compensation"] is not None
    assert "从未" in out["basis"]


def test_open_cabinet_with_other_item_not_counted(client):
    make_cabinet("VIS-C", "ITEM-VIS-C-OTHER")
    enter(client, "V-4", "ITEM-VIS-C-TARGET", 5)
    advance(client, 600)
    out = exit_visit(client, "V-4")
    assert out["longest_duration_seconds"] == 0
    assert out["longest_segment"] is None
    assert out["compensation"] is not None


def test_stop_and_reopen_splits_continuity(client):
    make_cabinet("VIS-D", "ITEM-VIS-D")
    enter(client, "V-5", "ITEM-VIS-D", 10)
    advance(client, 300)

    # 停柜（换展开始）切断连续开放
    job = client.post("/api/jobs", json={"cabinet_no": "VIS-D", "new_item_no": "ITEM-VIS-D2"})
    assert job.status_code == 201, job.text
    advance(client, 120)
    jid = job.json()["job_id"]
    client.post("/sim/devices/VIS-D/sync")          # 清屏 → CLEARED
    client.post(f"/api/jobs/{jid}/register",
                json={"job_id": jid, "physical_item_no": "ITEM-VIS-D2"})
    advance(client, 30)
    client.post("/sim/devices/VIS-D/sync")          # 新签回报 → 放行
    advance(client, 300)
    out = exit_visit(client, "V-5")

    assert out["fulfilled"] is False
    assert len(out["segments"]) == 1
    assert out["segments"][0]["cabinet_no"] == "VIS-D"
    assert out["longest_duration_seconds"] <= 300 + TOL
    assert out["longest_duration_seconds"] >= 300 - TOL
    reasons = {r["reason"] for r in out["basis_ledger"] if r["cabinet_no"] == "VIS-D"}
    assert "swap_start" in reasons


def _iso_naive_utc(value: datetime) -> str:
    """FastAPI 把 naive 结果按 UTC 序列化（Z 结尾）；这里生成同样的串。"""
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.isoformat() + "Z"


def test_stop_or_reopen_colliding_with_exit_uses_state_effective_before_exit(client):
    make_cabinet("VIS-E", "ITEM-VIS-E")
    enter(client, "V-6", "ITEM-VIS-E", 5)
    advance(client, 600)

    # 让“离馆办理时刻”固定，停柜记录恰好写在同一时刻（撞在一起）
    fixed = clock.now() + timedelta(seconds=10)
    db = db_module.SessionLocal()
    db.add(CabinetStateChange(cabinet_no="VIS-E", effective_at=fixed.replace(tzinfo=None),
                              is_open=False, item_no=None, reason="collide_stop"))
    db.commit()
    db.close()

    with patch("app.clock.now", return_value=fixed):
        out = exit_visit(client, "V-6")

    # 停柜与离馆同刻，但离馆办成前它尚未生效 → 仍按开放算到离馆
    assert out["longest_segment"] is not None
    assert out["longest_segment"]["end_at"] == _iso_naive_utc(fixed)
    assert out["longest_duration_seconds"] >= 600 - TOL
    # 台账快照严格只含离馆前已生效记录，同刻停柜不在依据里
    assert all(r["reason"] != "collide_stop" for r in out["basis_ledger"])

    # 对照：早 1 秒生效的停柜必须在离馆前截断片段（约 609 秒，而非完整 610）
    make_cabinet("VIS-F", "ITEM-VIS-F")
    enter(client, "V-7", "ITEM-VIS-F", 5)
    advance(client, 600)
    fixed2 = clock.now() + timedelta(seconds=10)
    db = db_module.SessionLocal()
    db.add(CabinetStateChange(cabinet_no="VIS-F",
                              effective_at=fixed2.replace(tzinfo=None) - timedelta(seconds=1),
                              is_open=False, item_no=None, reason="early_stop"))
    db.commit()
    db.close()
    with patch("app.clock.now", return_value=fixed2):
        out2 = exit_visit(client, "V-7")
    assert out2["longest_duration_seconds"] <= 610 - 1 + TOL
    assert out2["longest_segment"]["end_at"] == _iso_naive_utc(
        fixed2.replace(tzinfo=None) - timedelta(seconds=1))


def test_duplicate_entry_rejected(client):
    make_cabinet("VIS-G", "ITEM-VIS-G")
    enter(client, "V-8", "ITEM-VIS-G", 5)
    r = client.post("/api/visits/enter", json={
        "visit_no": "V-8", "item_no": "ITEM-VIS-G", "required_minutes": 5})
    assert r.status_code == 409
    exit_visit(client, "V-8")
    r = client.post("/api/visits/enter", json={
        "visit_no": "V-8", "item_no": "ITEM-VIS-G", "required_minutes": 5})
    assert r.status_code == 409
    assert client.get("/api/visits/NOPE").status_code == 404
