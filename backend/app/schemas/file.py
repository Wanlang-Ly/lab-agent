from pydantic import BaseModel


class FileResponse(BaseModel):
  original_name:str
  dish_name:str
  size:int
  url:str