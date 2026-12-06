"""服务端时钟。

入馆、离馆以及每次柜况变化都以服务端办理时刻为准。统一从这里取时间，
业务代码不接受客户端传入的时间。

演示/测试用的逻辑快进只改变本进程内“服务端当前时刻”的偏移量，
所有业务仍只从 `now()` 取时间，不会读取客户端时间参数。
"""
import threading
from datetime import datetime, timedelta, timezone


_LOCK = threading.Lock()
_OFFSET_SECONDS = 0.0


def now() -> datetime:
    """当前服务端时间（带 UTC 时区，含进程内演示快进偏移）。"""
    with _LOCK:
        offset = _OFFSET_SECONDS
    return datetime.now(timezone.utc) + timedelta(seconds=offset)


def now_naive() -> datetime:
    """数据库 DateTime 列使用 naive UTC，便于 SQLite 比较与持久化。"""
    return now().replace(tzinfo=None)


def as_naive_utc(value: datetime) -> datetime:
    """SQLite 的 DateTime 列不保留时区，比较前统一成 naive UTC。"""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def iso(value: datetime | None) -> str | None:
    """输出带 UTC 时区标记的 ISO 时间。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def advance(seconds: float) -> float:
    """只进不退地快进服务端时钟（演示/测试用），返回累计偏移秒数。"""
    if seconds < 0:
        raise ValueError("时钟只能向前快进")
    global _OFFSET_SECONDS
    with _LOCK:
        _OFFSET_SECONDS += float(seconds)
        return _OFFSET_SECONDS


def offset_seconds() -> float:
    with _LOCK:
        return _OFFSET_SECONDS


def set_offset(seconds: float) -> float:
    """直接设置偏移（仅供测试夹具使用，不对外暴露成 HTTP 接口）。"""
    global _OFFSET_SECONDS
    with _LOCK:
        _OFFSET_SECONDS = float(seconds)
        return _OFFSET_SECONDS
