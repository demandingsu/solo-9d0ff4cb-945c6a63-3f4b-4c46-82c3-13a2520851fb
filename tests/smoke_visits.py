"""前台参观全流程 HTTP 冒烟：入馆 → 换展停柜 → 放行 → 离馆发补看凭据 → 重复离馆。

用法：python tests/smoke_visits.py [base_url]
依赖 scripts 里的演示时钟快进接口（/api/demo/clock/advance）。
"""
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8011"


def step(title):
    print(f"\n=== {title} ===")


def main():
    c = httpx.Client(base_url=BASE, timeout=10)

    step("0. 台账基线（种子展柜均已开放）")
    print([r for r in c.get("/api/cabinet-ledger").json() if r["reason"] == "seed"])

    step("1. 入馆：指定 CAB-001 的 ITEM-OLD-001，约定 10 分钟")
    v = c.post("/api/visits/enter", json={
        "visit_no": "SMOKE-VISIT-1",
        "item_no": "ITEM-OLD-001",
        "required_minutes": 10,
    }).json()
    print(v["state"], "| entry_at =", v["entry_at"])

    step("2. 服务端时钟快进 300 秒（真实参观 5 分钟，展柜一直开放）")
    print(c.post("/api/demo/clock/advance", json={"seconds": 300}).json())

    step("3. 换展停柜：CAB-001 发起换展（停柜立即生效）")
    job = c.post("/api/jobs", json={"cabinet_no": "CAB-001",
                                    "new_item_no": "ITEM-NEW-VISIT"}).json()
    jid = job["job_id"]
    print(job["status"])

    step("4. 再快进 120 秒，此时展柜停用中")
    c.post("/api/demo/clock/advance", json={"seconds": 120})

    step("5. 完成换展：清屏 → 登记 → 新展签读回正确 → 放行")
    c.post("/sim/devices/CAB-001/sync")
    c.post(f"/api/jobs/{jid}/register",
           json={"job_id": jid, "physical_item_no": "ITEM-NEW-VISIT"})
    c.post("/sim/devices/CAB-001/sync")
    print(c.get(f"/api/jobs/{jid}").json()["status"])
    c.post("/api/demo/clock/advance", json={"seconds": 60})

    step("6. 离馆：最长一段只有停柜前约 5 分钟 < 约定 10 分钟 → 发补看凭据")
    out = c.post("/api/visits/SMOKE-VISIT-1/exit").json()
    print("outcome =", out["outcome"], "| fulfilled =", out["fulfilled"])
    print("longest =", out["longest_segment"])
    print("compensation =", out["compensation"])
    print("basis =", out["basis"])

    step("7. 重复办理离馆：返回原结论/依据/凭据，不重算")
    again = c.post("/api/visits/SMOKE-VISIT-1/exit").json()
    print("replayed =", again["replayed"],
          "| compensation 不变 =", again["compensation"] == out["compensation"],
          "| exit_at 不变 =", again["exit_at"] == out["exit_at"])

    step("8. 换展后再入馆，展柜已按新展品放行：指定新展品满 10 分钟 → 已兑现")
    v2 = c.post("/api/visits/enter", json={
        "visit_no": "SMOKE-VISIT-2",
        "item_no": "ITEM-NEW-VISIT",
        "required_minutes": 10,
    })
    assert v2.status_code == 201, v2.text
    c.post("/api/demo/clock/advance", json={"seconds": 600})
    out2 = c.post("/api/visits/SMOKE-VISIT-2/exit").json()
    print("outcome =", out2["outcome"], "| cabinet =",
          out2["longest_segment"]["cabinet_no"], "| duration =",
          out2["longest_segment"]["duration_seconds"])

    assert out["compensation"] is not None and out["fulfilled"] is False
    assert out["longest_segment"]["cabinet_no"] == "CAB-001"
    assert out["longest_segment"]["duration_seconds"] <= 300 + 5
    assert again["replayed"] is True
    assert again["compensation"] == out["compensation"]
    assert out2["fulfilled"] is True
    print("\nVISIT SMOKE OK")


if __name__ == "__main__":
    main()
