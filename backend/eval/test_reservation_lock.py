"""并发锁回归测试：创建预约前必须锁实验室行，校验失败必须回滚释放锁。

这里用假 Session 记录调用，不连接 MySQL；真正的行锁行为由 MySQL InnoDB 保证。

运行（在 backend 目录下）：
    python eval/test_reservation_lock.py
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-only")
os.environ.setdefault("LLM_API_KEY", "test-only")
os.environ.setdefault("LLM_MODEL", "test-only")
os.environ.setdefault("LLM_BASE_URL", "http://127.0.0.1")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.common.exceptions import BusinessException  # noqa: E402
from app.models.equipment import Equipment  # noqa: E402
from app.models.lab import Lab  # noqa: E402
from app.models.reservation import Reservation  # noqa: E402
from app.schemas.reservation import ReservationCreateRequest  # noqa: E402
from app.services import reservation_service  # noqa: E402


class FakeQuery:
    def __init__(self, calls, result):
        self.calls = calls
        self.result = result

    def filter(self, *args, **kwargs):
        return self

    def with_for_update(self):
        self.calls["with_for_update"] = True
        return self

    def first(self):
        return self.result


class FakeDB:
    def __init__(self, lab, equipment, conflict):
        self.lab = lab
        self.equipment = equipment
        self.conflict = conflict
        self.calls = {
            "with_for_update": False,
            "added": False,
            "committed": False,
            "rolled_back": False,
        }

    def query(self, model):
        if model is Lab:
            return FakeQuery(self.calls, self.lab)
        if model is Equipment:
            return FakeQuery(self.calls, self.equipment)
        if model is Reservation:
            return FakeQuery(self.calls, self.conflict)
        raise AssertionError(f"unexpected model: {model}")

    def add(self, obj):
        self.calls["added"] = True

    def commit(self):
        self.calls["committed"] = True

    def rollback(self):
        self.calls["rolled_back"] = True


def make_data():
    return ReservationCreateRequest(
        lab_id=1,
        equipment_id=5,
        date="2099-01-01",
        start_time="10:00",
        end_time="11:00",
    )


def main() -> None:
    user = SimpleNamespace(id=1)
    lab = SimpleNamespace(id=1, status=1, open_time="08:00", close_time="22:00")
    equipment = SimpleNamespace(id=5, lab_id=1, status=1)

    # 1. 正常创建：必须加锁，提交后不该回滚
    db = FakeDB(lab, equipment, conflict=None)
    reservation_service.create_reservation(db, user, make_data())
    assert db.calls["with_for_update"] is True, "创建预约前没有锁实验室行"
    assert db.calls["added"] is True and db.calls["committed"] is True
    assert db.calls["rolled_back"] is False

    # 2. 时段冲突：必须抛业务异常并回滚，释放锁
    db = FakeDB(lab, equipment, conflict=SimpleNamespace(id=99))
    try:
        reservation_service.create_reservation(db, user, make_data())
    except BusinessException as exc:
        assert "该时段已预约" in exc.message, exc.message
    else:
        raise AssertionError("冲突预约没有被拦截")
    assert db.calls["rolled_back"] is True, "冲突后没有回滚释放锁"
    assert db.calls["committed"] is False

    # 3. 设备归属错误：校验失败也要回滚
    db = FakeDB(lab, SimpleNamespace(id=5, lab_id=2, status=1), conflict=None)
    try:
        reservation_service.create_reservation(db, user, make_data())
    except BusinessException as exc:
        assert "设备不属于" in exc.message, exc.message
    else:
        raise AssertionError("设备归属错误没有被拦截")
    assert db.calls["rolled_back"] is True, "校验失败后没有回滚释放锁"

    print("OK: 创建预约前锁实验室行；冲突/校验失败都会回滚释放锁。")


if __name__ == "__main__":
    main()
