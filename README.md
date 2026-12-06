# 展柜换件 + 前台参观补看 API（FastAPI + SQLite + 电子纸模拟器）

博物馆展柜换展场景：换展必须先清掉电子纸上的旧展签，馆员才能挪件；
实物号相符才发新展签，读回正确的展品号才准开放。内置可**断线、丢回执**的
电子纸标签模拟器，支持恢复后续办，并保证**迟到的旧回报不能推进当前换展**。
另提供前台参观计时：按柜况台账结算**最长一段连续可看时间**，达标记已兑现，
未达标发**补看凭据**。

## 启动

```bash
docker compose up --build
# 打开 http://localhost:8000/docs 即可在 Swagger UI 直接演示
```

SQLite 数据持久化在 compose 卷 `museum-data`（容器内 `/data/museum.db`）。
首次启动自动建表并写入 3 个演示展柜 `CAB-001/002/003`。

本地无 Docker 时：

```bash
python -m venv --without-pip .venv   # 或普通 venv
pip install -r requirements.txt
DB_PATH=data/museum.db uvicorn app.main:app --reload
```

## 工单状态机

```
CLEARING ──清屏指令回报为空白──▶ CLEARED ──实物号相符，下发新展签(gen+1)──▶ PUBLISHING
   │                              │
   │                              └──实物号不符──▶ REJECTED（终态：展签留空、展柜不开放）
   └──任意非终态可 abort──▶ ABORTED（终态）
PUBLISHING ──读回展品号与登记号一致──▶ OPEN（终态：展柜开放、实物号登记上柜）
```

- 每次下发指令 `generation + 1`，工单记录当前期望代号；
- 回报代号小于期望代号 → 记 `STALE_REPORT` 流水，**绝不推进状态**；
- 回报代号一致但显示内容不符（该空白时非空白 / 该显示新号时不对）→ 记 `CONFLICT`，停在原步骤。

## API

### 馆员流程 `/api`
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/jobs` | 发起换展（柜号+新展品号），自动下发清屏指令 |
| GET | `/api/jobs/{id}` | 查当前状态、卡点原因（离线/等回报/内容冲突）、完整事件流水 |
| GET | `/api/jobs` | 全部工单，可 `?cabinet_no=` 过滤 |
| POST | `/api/jobs/{id}/register` | 登记上柜实物号；错号退回（REJECTED，展签留空），对号发新签 |
| POST | `/api/jobs/{id}/abort` | 放弃工单 |
| GET | `/api/cabinets` | 展柜开放状态与当前实物号 |

### 电子纸模拟器 `/sim`
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/sim/devices/{柜号}/online` | `{"online": false}` 断线 / `true` 恢复 |
| POST | `/sim/devices/{柜号}/drop-receipts` | 开关丢回执（指令照执行、屏幕照更新，回报截留） |
| POST | `/sim/devices/{柜号}/sync` | 设备联网同步：拉取排队指令逐条执行并回报；离线则拒绝 |
| POST | `/sim/sync-all` | 一键同步所有在线设备 |
| GET/POST | `/sim/devices/{柜号}/held`、`/deliver-receipts`、`/discard-held` | 查看/补发/丢弃截留回执（补发即制造迟到旧回报） |
| POST | `/sim/devices/{柜号}/report-current` | 设备按当前屏幕重发回报（恢复后重发场景） |

### 前台参观 `/api`
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/visits/enter` | 入馆登记：`{visit_no, item_no, required_minutes}`；入馆时刻由服务端记 |
| POST | `/api/visits/{visit_no}/exit` | 离馆办理：按柜况台账结算，返回最长一段、结论与凭据；重复办理原样返回 |
| GET | `/api/visits/{visit_no}` | 查询参观记录（未离馆为进行中视图，已离馆为固化结论） |
| GET | `/api/cabinet-ledger` | 柜况台账（可 `?cabinet_no=`）：每次停柜/放行及柜账展品号的生效时刻 |
| POST/GET | `/api/demo/clock/advance`、`/api/demo/clock` | 演示用服务端时钟快进（只进不退），便于在 /docs 现场演示分钟级参观 |

#### 补看规则
- **只认柜况台账**：某展柜在一段时间内连续开放、且柜账展品号始终**等于**入馆时指定展品，才算可看时间；
  计入的是这一段的起止、柜号与时长，跨展柜取**最长一段**，从未开放则时长记 0。
- 换展停柜（`POST /api/jobs`）与读回正确后的放行各追加一条台账，切断/恢复连续开放。
- **停柜或放行与离馆撞在同一时刻**：只认离馆办成前已生效的柜况——同刻停柜不算生效，仍开放的算到离馆时刻；
  同刻放行也不算提前生效（依据里不含它）。
- 最长一段 ≥ 约定分钟数 → `outcome=fulfilled`、`fulfilled=true`、无凭据；
  否则 `outcome=compensation_issued` 并发 `RECOMP-...` 补看凭据。
- 离馆结论连同依据（`basis` 文字 + `basis_ledger` 台账快照）一并固化；重复办理离馆返回原结论、原依据、原凭据（`replayed:true`），不重算。

## /docs 演示脚本（建议顺序）

1. `POST /api/jobs`：`{"cabinet_no":"CAB-001","new_item_no":"ITEM-NEW-100"}` → CLEARING
2. `POST /sim/devices/CAB-001/online` `{"online":false}` 断线
3. `POST /sim/devices/CAB-001/sync` → 被拒；`GET /api/jobs/{id}` 看到 `stuck_reason` 说明卡在离线
4. `online` 恢复 `true`，再 `sync` → 读回空白，CLEARED
5. `POST /api/jobs/{id}/register` 正确实物号 → PUBLISHING；`sync` → 读回正确，OPEN
6. 错号演示：对 CAB-002 走 1、3 步后 register 一个错误实物号 → REJECTED，展签留空、展柜不开放
7. 迟到回报演示：先 `drop-receipts:true` 再对 CAB-003 发起换展并 sync（回报截留），
   `deliver-receipts` 补发推进到 CLEARED；register 后调 `report-current`
   （旧代号重发）→ 返回 `stale:true`、状态不变、流水出现 STALE_REPORT；最后 sync 才 OPEN

### 前台补看演示（可紧接上面，也可在全新库上单独走）

1. `POST /api/demo/clock/advance` `{"seconds":1}` 确认演示时钟可用（或跳过，直接用真实时间）
2. `POST /api/visits/enter`：`{"visit_no":"V-DEMO-1","item_no":"ITEM-OLD-001","required_minutes":10}`
3. `POST /api/demo/clock/advance` `{"seconds":300}`（模拟展览 5 分钟，柜子一直开放）
4. `POST /api/jobs` 对 CAB-001 发起换展 → 台账立即记停柜，连续开放被打断
5. `POST /api/demo/clock/advance` `{"seconds":120}`；再 `sync` → CLEARED →
   `register` 正确实物号 → `sync` → OPEN（放行重新开放，但已不是指定旧展品）
6. `POST /api/visits/V-DEMO-1/exit` → 最长一段约 300 秒 < 600 秒，
   `outcome=compensation_issued`、`compensation=RECOMP-...`、`basis` 说明依据
7. 再 `POST /api/visits/V-DEMO-1/exit` → `replayed:true`，凭据/离馆时刻/依据与上次一致
8. 对照：`POST /api/visits/enter` `{"visit_no":"V-DEMO-2","item_no":"ITEM-NEW-100","required_minutes":10}`
   → `POST /api/demo/clock/advance` `{"seconds":600}` → `exit` → `fulfilled=true`、无凭据
9. `GET /api/cabinet-ledger?cabinet_no=CAB-001` 查看每次停柜/放行的生效时刻

## 测试

```bash
pip install -r requirements.txt
pytest -q                      # 14 组单测：换展 5 组 + 前台参观/补看 9 组
python tests/smoke_demo.py     # 换展流程 HTTP 端到端冒烟（需已启动服务）
python tests/smoke_visits.py   # 前台参观/补看 HTTP 端到端冒烟（需已启动服务，建议全新库）
```
