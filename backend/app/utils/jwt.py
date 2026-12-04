import jwt
from datetime import datetime, timedelta

from app.config import settings


def create_access_token(user_id:int)->str:
  """ 创建JWT token """
  expire=datetime.now()+timedelta(hours=settings.JWT_EXPIRE_HOURS)

  payload={"user_id":user_id,"exp":expire}#exp是固定的key，不能写成别的

  token=jwt.encode(payload,settings.JWT_SECRET_KEY,algorithm=settings.JWT_ALGORITHM)

  return token

def decode_access_token(token:str)->dict:
  """ 解析JWT token """
  return jwt.decode(token,settings.JWT_SECRET_KEY,algorithms=[settings.JWT_ALGORITHM])
