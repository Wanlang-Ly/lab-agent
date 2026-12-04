from sqlalchemy.orm import sessionmaker
from sqlalchemy import create_engine
from app.config import settings
from sqlalchemy.orm import Mapped, mapped_column,DeclarativeBase
from datetime import datetime
from sqlalchemy import DateTime


engine=create_engine(settings.DATABASE_URL)

#数据库session会话的连接工厂
SessionLocal=sessionmaker(bind=engine,autoflush=False)

def get_db():
    db=SessionLocal()
    try:
        yield db
    finally:
        db.close()

class Base(DeclarativeBase):
    id:Mapped[int]=mapped_column(
      primary_key=True,autoincrement=True,comment="主键ID",sort_order=-1
    )
    created_time:Mapped[datetime]=mapped_column(
      DateTime,default=datetime.now,comment="创建时间"
    )
    updated_time:Mapped[datetime]=mapped_column(
      DateTime,default=datetime.now,onupdate=datetime.now,comment="更新时间"
    )
