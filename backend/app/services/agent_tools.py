import json
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session
from langchain_core.tools import tool

from app.common.exceptions import BusinessException
from app.models.user import User
from app.models.reservation import Reservation
from app.services import kb_service, lab_service, equipment_service, reservation_service


@dataclass
class AgentContext:
    """一次对话请求内的共享状态：写权限 + 引用收集。"""

    allow_write: bool = False
    citations: list = field(default_factory=list)
    _citation_index: dict = field(default_factory=dict, repr=False)

    def register_citations(self, results: list) -> list:
        """把检索结果登记为稳定编号，重复片段复用同一个编号。"""
        registered = []
        for item in results:
            key = (item.get("source", ""), item.get("content", ""))
            index = self._citation_index.get(key)
            if index is None:
                index = len(self.citations) + 1
                self._citation_index[key] = index
                self.citations.append(
                    {
                        "index": index,
                        "source": item.get("source", ""),
                        "snippet": (item.get("content") or "")[:200],
                        "score": item.get("score", 0),
                    }
                )
            registered.append((index, item))
        return registered


def build_read_tools(db: Session, current_user: User, ctx: AgentContext):
    """只读工具：只查知识库、实验室、设备和日期，不能写库。"""

    @tool
    def search_lab_docs(query: str) -> str:
        """根据用户的提问检索实验室知识库，返回带 [资料N] 编号的片段"""
        try:
            results = kb_service.search(query)
            if not results:
                return "[NO_HIT] 知识库没有检索到相关资料。请如实告诉用户，不要编造。"
            registered = ctx.register_citations(results)
            parts = []
            for index, item in registered:
                parts.append(f"[资料{index}] 来源：{item['source']}\n{item['content']}")
            return "\n\n".join(parts)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @tool
    def list_open_labs(keywords: str = "") -> str:
        """查询开放的实验室列表"""
        try:
            keywords = keywords.strip() or None
            page = lab_service.get_lab_page_list(
                db, page=1, page_size=10, keywords=keywords, status=1
            )
            rows = [
                {
                    "id": item.id,
                    "name": item.name,
                    "location": item.location,
                    "capacity": item.capacity,
                    "open_time": item.open_time,
                    "close_time": item.close_time,
                }
                for item in page.list
            ]
            return json.dumps({"total": page.total, "labs": rows}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @tool
    def list_lab_equipments(lab_id: int, keywords: str = "") -> str:
        """查询某个实验室的设备列表"""
        try:
            keywords = keywords.strip() or None
            page = equipment_service.get_equipment_page_list(
                db, lab_id=int(lab_id), page=1, page_size=10, keywords=keywords
            )
            rows = [
                {
                    "id": item.id,
                    "name": item.name,
                    "lab_id": item.lab_id,
                    "lab_name": item.lab_name,
                    "spec": item.spec,
                    "quantity": item.quantity,
                    "status": item.status,
                }
                for item in page.list
            ]
            return json.dumps(
                {"total": page.total, "equipments": rows}, ensure_ascii=False
            )
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    @tool
    def get_today() -> str:
        """获取服务器当前的日期"""
        return datetime.now().strftime("%Y-%m-%d")

    return [search_lab_docs, list_open_labs, list_lab_equipments, get_today]


def build_write_tools(db: Session, current_user: User, ctx: AgentContext):
    """写操作工具：在只读工具之外，额外提供创建预约。"""
    tools = build_read_tools(db, current_user, ctx)

    @tool
    def create_lab_reservation(
        lab_id: int,
        date: str,
        start_time: str,
        end_time: str,
        equipment_id: int | None = None,
        remark: str | None = None,
    ) -> str:
        """创建预约单预约实验室或设备；只有用户明确确认后才能调用"""
        if not ctx.allow_write:
            return json.dumps(
                {
                    "ok": False,
                    "error": "当前为只读模式，未获得写权限，不能创建预约",
                },
                ensure_ascii=False,
            )
        try:
            data = Reservation(
                lab_id=lab_id,
                equipment_id=equipment_id,
                date=date,
                start_time=start_time,
                end_time=end_time,
                remark=remark,
            )
            reservation_service.create_reservation(db, current_user, data)
            return json.dumps(
                {
                    "ok": True,
                    "message": "预约已提交，请等待管理员审核",
                    "lab_id": lab_id,
                    "equipment_id": equipment_id,
                    "date": date,
                    "start_time": start_time,
                    "end_time": end_time,
                },
                ensure_ascii=False,
            )
        except BusinessException as exc:
            return json.dumps({"ok": False, "error": exc.message}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    tools.append(create_lab_reservation)
    return tools
