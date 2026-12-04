import json
from fastapi import APIRouter,Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.common.response import Response
from app.database import get_db
from app.dependences.auth import get_current_user
from app.models.user import User
from app.schemas.ai import ChatRequest
from app.services import ai_service,agent_service
from app.schemas.ai import ChatMessage
router=APIRouter(prefix="/ai",tags=["AI相关的API"])

"""
@router.post("/chat")
def chat(
    data:ChatRequest,
    current_user:User=Depends(get_current_user),
    db:Session=Depends(get_db)
):
    content=agent_service.run_agent(db,current_user,data)
    return Response.success(data=ChatMessage(role="assistant",content=content))
"""

@router.post("/chat-stream")
async def chat_stream(
    data:ChatRequest,
    current_user:User=Depends(get_current_user),
    db:Session=Depends(get_db)
):
    async def envent_gen():
        async for event in agent_service.stream_agent(db,current_user,data):
            yield f"data:{json.dumps(event,ensure_ascii=False)}\n\n"
    return StreamingResponse(
        envent_gen(),
        media_type="text/event-stream",# 告诉浏览器这是 SSE 流
        headers={
        "Cache-Control":"no-cache",
        "Connection":"keep-alive",
        "X-Accel-Buffering":"---no",  # Nginx 避免整段吐出去
    })
