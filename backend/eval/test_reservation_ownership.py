"""设备归属回归测试：预约设备时，设备必须属于所选实验室。

运行（在 backend 目录下）：
    python eval/test_reservation_ownership.py

使用内存 SQLite，不读写 MySQL 数据。
"""
import os
import sys
from pathlib import Path

# app.database 会在 import 时读取配置；这里先放一份无害的默认值，
# 避免本机没有 .env 时测试无法导入。
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("JWT_SECRET_KEY", "test-only")
os.environ.setdefault("LLM_API_KEY", "test-only")
os.environ.setdefault("LLM_MODEL", "test-only")
os.environ.setdefault("LLM_BASE_URL", "http://127.0.0.1")

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.common.exceptions import BusinessException  # noqa: E402
from app.database import Base  # noqa: E402
from app.models.equipment import Equipment  # noqa: E402
from app.models.lab import Lab  # noqa: E402
from app.models.reservation import Reservation  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.reservation import ReservationCreateRequest  # noqa: E402
from app.services import reservation_service  # noqa: E402


def build_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def seed(db):
    user = User(username="tester", password="x", name="测试用户", role="student", status=1)
    lab_a = Lab(name="实验室A", status=1, open_time="08:00", close_time="22:00")
    lab_b = Lab(name="实验室B", status=1, open_time="08:00", close_time="22:00")
    db.add_all([user, lab_a, lab_b])
    db.commit()
    db.refresh(user)
    db.refresh(lab_a)
    db.refresh(lab_b)

    equipment = Equipment(lab_id=lab_a.id, name="显微镜", status=1, quantity=1)
    db.add(equipment)
    db.commit()
    db.refresh(equipment)
    return user, lab_a, lab_b, equipment


def main() -> None:
    db = build_session()
    try:
        user, lab_a, lab_b, equipment = seed(db)

        # 错配：设备属于 A，却用 B 预约，必须拒绝
        mismatched = ReservationCreateRequest(
            lab_id=lab_b.id,
            equipment_id=equipment.id,
            date="2099-01-01",
            start_time="10:00",
            end_time="11:00",
        )
        try:
            reservation_service.create_reservation(db, user, mismatched)
        except BusinessException as exc:
            assert "设备不属于" in exc.message, exc.message
        else:
            raise AssertionError("错配的设备归属没有被拦截")

        # 正确：设备属于 A，用 A 预约应成功
        matched = ReservationCreateRequest(
            lab_id=lab_a.id,
            equipment_id=equipment.id,
            date="2099-01-01",
            start_time="10:00",
            end_time="11:00",
        )
        reservation_service.create_reservation(db, user, matched)
        count = db.query(Reservation).count()
        assert count == 1, f"正确预约应写入 1 条，实际 {count}"

        print("OK: 设备归属错配被拒绝，正确归属可正常创建预约。")
    finally:
        db.close()


if __name__ == "__main__":
    main()
