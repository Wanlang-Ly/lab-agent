import logging
from typing import Any, Literal

from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.common.exceptions import BusinessException
from app.config import settings
from app.models.user import User
from app.schemas.ai import ChatRequest
from app.services import agent_tools
from app.services.agent_tools import AgentContext

logger = logging.getLogger(__name__)

READ_SYSTEM_PROMPT = """你是智能实验室预约系统的只读助手，回答要简洁。
你可以：
1. 使用 search_lab_docs 查询实验室的规则、安全、开放时间等问题
2. 使用 list_open_labs / list_lab_equipments 查询真实的实验室和设备
3. 使用 get_today 进行日期换算
## 必须遵守
当用户提到今天、明天、后天等日期时，先调用 get_today 获取日期，不要直接说“我需要确定日期”。
如果 search_lab_docs 返回的内容以 [NO_HIT] 开头，说明知识库没有相关资料，请如实告诉用户，不要编造。
你不能创建预约，也没有创建预约的工具。用户要预约时，先帮他查清楚实验室/设备，并复述：实验室ID与名称（或设备ID和名称）、日期、开始时间、结束时间；然后明确说“请确认以上信息，确认无误请回复「确认预约」”。
在用户明确回复「确认预约」之前，不要说预约已提交，也不要说“已经帮你预约”。
工作流的确认环节里如果缺少 lab_id，请先 list_open_labs 查到 lab_id，不要瞎写。
工作流的确认环节里如果缺少 equipment_id，请先 list_lab_equipments 查到 equipment_id，不要瞎写。
不要瞎编数据库里没有的实验室或者设备信息。
如果是问实验室规则、安全、设备使用、收费等政策问题，优先调用 search_lab_docs；如果是问某个实验室的开放时间，优先调用 list_open_labs 查询真实数据，不要凭空回复。
引用知识库资料时，请在句末标注 [资料N]，N 与检索结果里的编号一致。
"""

WRITE_SYSTEM_PROMPT = """你是智能实验室预约系统的预约执行助手，回答要简洁。
用户已经在上一轮确认了预约信息。请从对话历史中提取：实验室ID与名称（或设备ID和名称）、日期、开始时间、结束时间，然后调用 create_lab_reservation。
如果历史里缺少必要参数，不要编造，先向用户询问。
如果 create_lab_reservation 返回 ok=false，请把错误原因如实告诉用户，不要假装成功。
预约成功后状态是待审核，必须管理员确认后实验室（或设备）才能使用。
你可以使用 search_lab_docs 查询规则，但不要用它替代预约参数确认。
引用知识库资料时，请在句末标注 [资料N]，N 与检索结果里的编号一致。
"""

ROUTER_SYSTEM_PROMPT = """你是意图分诊器。根据对话历史判断用户最后一句话应该交给哪个助手处理。
只输出 JSON，不要输出其他内容：
{"target": "read" 或 "write", "confirmed": true 或 false, "reason": "简短原因"}

规则：
- target=read：用户在咨询政策、规则、开放时间、安全规范，或查询实验室/设备，或只是表达预约意向但还没有确认具体信息。
- target=write：用户要提交预约，并且助手上一轮已经复述了实验室/设备、日期、开始时间和结束时间，用户最后一句话明确表示确认（例如“确认预约”“就这个”“就这样预约”“可以，提交吧”）。
- 如果用户只是说“帮我预约明天下午的实验室”，但助手还没有复述具体信息，target=read，confirmed=false。
- 不确定时一律 target=read，confirmed=false。
"""

TOOL_LABELS = {
    "search_lab_docs": "检索实验室知识库",
    "list_open_labs": "查询开放的实验室",
    "list_lab_equipments": "查询实验室设备",
    "create_lab_reservation": "创建预约单",
    "get_today": "获取今天的日期",
}

CONFIRM_WORDS = ("确认预约", "就这个", "就这样", "提交吧", "约吧")
SHORT_CONFIRM_WORDS = ("确认", "行", "好", "可以", "好的", "是的", "嗯", "对")


class RouteDecision(BaseModel):
    target: Literal["read", "write"] = "read"
    confirmed: bool = False
    reason: str = ""


class AgentState(MessagesState):
    target: str


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(part.get("text") or "")
        return "".join(parts)
    return str(content or "")


def _last_user_text(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return _message_text(message)
    return ""


def _last_assistant_text(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            return _message_text(message)
    return ""


def _is_confirmation(text: str) -> bool:
    text = (text or "").strip()
    if not text:
        return False
    if any(word in text for word in CONFIRM_WORDS):
        return True
    if text in SHORT_CONFIRM_WORDS:
        return True
    if text.startswith("确认") and len(text) <= 10:
        return not any(word in text for word in ("一下", "是否", "什么", "几点", "吗"))
    return False


def _looks_like_recap(text: str) -> bool:
    """上一轮助手是否复述了预约关键信息（时间 + 确认提示）。"""
    if not text:
        return False
    has_confirm = "确认" in text
    has_time = ":" in text or "：" in text or "点" in text
    return has_confirm and has_time


def _fallback_decision(messages: list) -> RouteDecision:
    """分诊模型不可用时的保守回退：只有确认语 + 上一轮复述才允许写。"""
    if _is_confirmation(_last_user_text(messages)) and _looks_like_recap(
        _last_assistant_text(messages)
    ):
        return RouteDecision(target="write", confirmed=True, reason="关键词回退")
    return RouteDecision(target="read", confirmed=False, reason="关键词回退")


def _build_history(data: ChatRequest) -> list:
    """前端的消息转成 LangChain 的消息对象"""
    history = []
    for message in data.messages:
        if message.role == "user" and message.content.strip():
            history.append(HumanMessage(content=message.content.strip()))
        elif message.role == "assistant" and message.content.strip():
            history.append(AIMessage(content=message.content.strip()))
    if not history:
        raise BusinessException(message="请输入您的对话内容")
    return history


def _tool_output_preview(output: Any, limit: int = 200) -> str:
    """把工具输出的结果收成短文本预览，避免整段的 JSON 污染输出区域"""
    if isinstance(output, ToolMessage):
        output = output.content
    text = output if isinstance(output, str) else str(output)
    return text if len(text) <= limit else text[:limit] + "..."


def _chunk_text(chunk: Any) -> str:
    """从模型的流式输出里拿到纯文本"""
    if chunk is None:
        return ""
    content = getattr(chunk, "content", None)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(part.get("text") or "")
        return "".join(parts)
    return str(content) if content is not None else ""


async def stream_agent(db: Session, current_user: User, data: ChatRequest):
    """
    生成器：边跑 agent 边 yield 事件，提供 SSE 输出给前端。
    事件类型：status | tool_start | tool_end | sources | token | done | error
    """
    try:
        history = _build_history(data)
        ctx = AgentContext()
        agent = build_agent(db, current_user, ctx)
        inputs = {"messages": history, "target": "read"}

        yield {"type": "status", "message": "正在思考..."}

        answer_text = ""
        sources_sent = False
        async for event in agent.astream_events(
            inputs, version="v2", config={"recursion_limit": 10}
        ):
            kind = event.get("event")
            if kind == "on_tool_start":
                name = event.get("name") or ""
                yield {
                    "type": "tool_start",
                    "name": name,
                    "label": TOOL_LABELS.get(name, name),
                }
            elif kind == "on_tool_end":
                name = event.get("name") or ""
                yield {
                    "type": "tool_end",
                    "name": name,
                    "label": TOOL_LABELS.get(name, name),
                    "preview": _tool_output_preview(
                        (event.get("data") or {}).get("output")
                    ),
                }
                if name == "search_lab_docs" and ctx.citations:
                    yield {"type": "sources", "items": list(ctx.citations)}
                    sources_sent = True
            elif kind == "on_chat_model_stream":
                metadata = event.get("metadata") or {}
                if metadata.get("langgraph_node") not in ("read_agent", "write_agent"):
                    continue
                text = _chunk_text((event.get("data") or {}).get("chunk"))
                if text:
                    answer_text += text
                    yield {"type": "token", "content": text}

        # 强制引用兜底：模型漏写 [资料N] 时，在正文末尾补上来源
        if ctx.citations and "[资料" not in answer_text:
            refs = "、".join(
                f"[资料{item['index']}] {item['source']}" for item in ctx.citations
            )
            yield {"type": "token", "content": f"\n\n参考资料：{refs}"}
        if ctx.citations and not sources_sent:
            yield {"type": "sources", "items": list(ctx.citations)}
        yield {"type": "done"}
    except BusinessException as e:
        yield {"type": "error", "message": e.message}
    except Exception:
        logger.exception("agent stream failed")
        yield {"type": "error", "message": "大模型调用失败，请稍后重试"}


def build_agent(db: Session, current_user: User, ctx: AgentContext):
    read_tools = agent_tools.build_read_tools(db, current_user, ctx)
    write_tools = agent_tools.build_write_tools(db, current_user, ctx)

    def make_llm(streaming: bool = True) -> ChatOpenAI:
        return ChatOpenAI(
            api_key=settings.LLM_API_KEY,
            base_url=settings.LLM_BASE_URL,
            model=settings.LLM_MODEL,
            temperature=0,
            streaming=streaming,
        )

    read_llm = make_llm().bind_tools(read_tools)
    write_llm = make_llm().bind_tools(write_tools)
    router_llm = make_llm(streaming=False).with_structured_output(RouteDecision)

    async def router_node(state: AgentState):
        messages = [SystemMessage(content=ROUTER_SYSTEM_PROMPT), *state["messages"]]
        try:
            decision = await router_llm.ainvoke(messages)
            if not isinstance(decision, RouteDecision):
                decision = _fallback_decision(state["messages"])
        except Exception:
            logger.exception("router failed, fallback to read")
            decision = _fallback_decision(state["messages"])

        # 硬闸门：分诊判断 + 用户确认语 + 上一轮助手复述，三者同时满足才允许写
        can_write = (
            decision.target == "write"
            and decision.confirmed
            and _is_confirmation(_last_user_text(state["messages"]))
            and _looks_like_recap(_last_assistant_text(state["messages"]))
        )
        ctx.allow_write = can_write
        return {"target": "write" if can_write else "read"}

    async def read_agent_node(state: AgentState):
        response = await read_llm.ainvoke(
            [SystemMessage(content=READ_SYSTEM_PROMPT), *state["messages"]]
        )
        return {"messages": [response]}

    async def write_agent_node(state: AgentState):
        response = await write_llm.ainvoke(
            [SystemMessage(content=WRITE_SYSTEM_PROMPT), *state["messages"]]
        )
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("router", router_node)
    graph.add_node("read_agent", read_agent_node)
    graph.add_node("write_agent", write_agent_node)
    graph.add_node("read_tools", ToolNode(read_tools))
    graph.add_node("write_tools", ToolNode(write_tools))

    graph.add_edge(START, "router")
    graph.add_conditional_edges(
        "router",
        lambda state: state.get("target", "read"),
        {"read": "read_agent", "write": "write_agent"},
    )
    graph.add_conditional_edges(
        "read_agent", tools_condition, {"tools": "read_tools", END: END}
    )
    graph.add_edge("read_tools", "read_agent")
    graph.add_conditional_edges(
        "write_agent", tools_condition, {"tools": "write_tools", END: END}
    )
    graph.add_edge("write_tools", "write_agent")
    return graph.compile()
