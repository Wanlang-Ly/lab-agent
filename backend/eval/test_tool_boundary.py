"""工具边界测试：证明只读子 Agent 拿不到写工具，且写闸门默认拒绝。

运行（在 backend 目录下）：
    python eval/test_tool_boundary.py
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from app.services import agent_service, agent_tools  # noqa: E402
from app.services.agent_tools import AgentContext  # noqa: E402


def tool_names(tools: list) -> set:
    return {tool.name for tool in tools}


def main() -> None:
    user = SimpleNamespace(id=1, role="user", status=1)

    read_ctx = AgentContext()
    read_tools = agent_tools.build_read_tools(None, user, read_ctx)
    read_names = tool_names(read_tools)
    assert "create_lab_reservation" not in read_names, "只读工具清单里出现了写工具"
    assert "search_lab_docs" in read_names, "只读工具清单缺少检索工具"

    write_ctx = AgentContext(allow_write=False)
    write_tools = agent_tools.build_write_tools(None, user, write_ctx)
    write_names = tool_names(write_tools)
    assert "create_lab_reservation" in write_names, "写工具清单缺少创建预约工具"

    write_tool = next(tool for tool in write_tools if tool.name == "create_lab_reservation")
    result = json.loads(
        write_tool.invoke(
            {
                "lab_id": 1,
                "date": "2099-01-01",
                "start_time": "10:00",
                "end_time": "11:00",
            }
        )
    )
    assert result["ok"] is False, "未授权时写工具不应成功"
    assert "只读" in result["error"], f"未授权错误信息不明确: {result}"

    citation_ctx = AgentContext()
    first = citation_ctx.register_citations(
        [{"source": "预约规则.md", "content": "预约最长 4 小时", "score": 0.9}]
    )
    second = citation_ctx.register_citations(
        [{"source": "预约规则.md", "content": "预约最长 4 小时", "score": 0.8}]
    )
    assert first[0][0] == second[0][0] == 1, "重复片段应复用同一个引用编号"
    assert len(citation_ctx.citations) == 1, "重复片段不应重复登记"

    graph = agent_service.build_agent(None, user, AgentContext())
    assert graph is not None, "LangGraph 图没有编译成功"

    assert agent_service._is_confirmation("确认预约")
    assert agent_service._is_confirmation("确认")
    assert not agent_service._is_confirmation("确认一下开放时间")
    assert agent_service._looks_like_recap(
        "请确认以上信息：2026-12-13 14:00-16:00 计算机实验室。"
    )
    assert not agent_service._looks_like_recap("请确认")

    recap = AIMessage(
        content=(
            "请确认以上信息：2026-12-13 14:00-16:00，计算机实验室 A。"
            "确认无误请回复「确认预约」。"
        )
    )
    confirmed = agent_service._fallback_decision(
        [HumanMessage(content="我想预约"), recap, HumanMessage(content="确认预约")]
    )
    assert confirmed.target == "write", "确认语 + 上一轮复述时，回退分诊应允许写"
    unconfirmed = agent_service._fallback_decision(
        [HumanMessage(content="帮我预约明天下午的实验室")]
    )
    assert unconfirmed.target == "read", "未确认时，回退分诊必须走只读"

    print(
        "OK: 只读工具清单没有写工具；未授权写调用被拒绝；引用编号稳定；"
        "图可编译；未确认时不会进入写分支。"
    )


if __name__ == "__main__":
    main()
