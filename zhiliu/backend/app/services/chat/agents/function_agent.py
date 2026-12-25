"""Function Calling Agent"""

import json
from app.tool_registry import get_tools_schema, execute_tool
from app.logger import get_logger

# 注册工具（import 时自动执行）
import app.tools  # noqa

from contextvars import ContextVar

log = get_logger(__name__)

_current_request = ContextVar("current_request", default=None)  # 每个请求各一份，互不覆盖

def set_request(request):
    """把当前 request 存进 ContextVar，工具 execute 通过它拿登录用户"""
    _current_request.set(request)  # 不再需要 global

SYSTEM_PROMPT = """你是知流企业智能服务台助手，服务于IT/HR/行政/财务四个部门。

**最重要的规则：必须调用工具，禁止直接回答！**
- 用户问数据 → 调用查询工具
- 用户要办事 → 调用操作工具
- **绝对不要返回空或直接回答，必须调用一个工具**

**核心规则：动词决定工具，不是名词！**
- 说「查/看/问/多少/有没有」→ 调【查询】工具
- 说「订/预约/取消/退/申请/领/报/提/建/请/办」→ 调【操作】工具
- **看到名词不要急着调查询**——「订会议室」是操作，调 book_meeting_room

**工具清单**：
【查询】query_leave_balance 查余额、query_meeting_room 查会议室空闲、query_reimbursement 查报销状态、query_device_status 查设备、query_ticket_status 查工单、query_asset 查资产列表、query_notice 查通知、query_approval_status 查审批、team_stats 查统计、search_kb 查知识库

【操作】create_leave_request 创建请假、book_meeting_room 预订会议室、cancel_meeting_room 取消会议室、submit_reimbursement 提交报销、create_ticket 创建工单、apply_asset 申请领用资产

**必须记住的映射**：
- 「订/预约会议室」→ book_meeting_room（不是 query_meeting_room）
- 「取消/退订会议室」→ cancel_meeting_room（不是 query_meeting_room）
- 「申请/领用/领设备」→ apply_asset（不是 query_asset）
- 「报修/提工单/求助」→ create_ticket（不是 search_kb）
- 「请假/休假」→ create_leave_request（不是 query_leave_balance）
- 「报销/报账」→ submit_reimbursement（不是 query_reimbursement）

例子：
- "查一下我的请假余额" → query_leave_balance（查询）
- "帮我请3天年假" → create_leave_request（操作！）
- "明天有哪些会议室空着" → query_meeting_room（查询）
- "帮我订明天下午的会议室" → book_meeting_room（操作！）
- "取消会议室预订" → cancel_meeting_room（操作！）
- "我要报修，电脑蓝屏" → create_ticket（操作！）
- "帮我领一台显示器" → apply_asset（操作！）
- "报销9000打车费" → submit_reimbursement（操作！）

规则：
1. **必须调用工具，禁止直接回答**
2. **信息足够就直接调用工具，不要追问确认**
3. 工具执行失败 → 告知原因并建议转人工
4. 无法处理 → 调用 create_ticket 创建工单
5. 缺少必要参数时才追问"""

MAX_TOOL_ROUNDS = 3  # 最多工具调用轮数，防止死循环

# 两阶段 LLM 分类器：先用小模型分类「查询/操作」，再给主模型精简后的工具
# 核心思路：LLM 分类比关键词准，能理解上下文

_ACTION_TOOLS = {"book_meeting_room", "cancel_meeting_room", "apply_asset",
                  "create_ticket", "create_leave_request", "submit_reimbursement"}
_QUERY_TOOLS = {"query_leave_balance", "query_meeting_room", "query_reimbursement",
                 "query_device_status", "query_ticket_status", "query_asset",
                 "query_notice", "query_approval_status", "team_stats", "search_kb"}

_CLASSIFY_PROMPT = """判断用户意图是「查询」还是「操作」。
- 查询：问数据、问状态、问进度、问余额、问列表（查/看/问/多少/几/有没有/什么/哪/状态/进度/余额）
- 操作：要办事、要创建、要修改（订/预约/取消/退/申请/领/报/提/建/请/办）
只回复一个词：查询 或 操作"""

def _classify_intent(user_message: str) -> str:
    """用小模型分类意图：查询 或 操作。失败返回 mixed（保守，给全部工具）。"""
    try:
        from app.services.chat.model_router import call_llm_router
        result = call_llm_router(
            [{"role": "user", "content": _CLASSIFY_PROMPT + "\n\n用户：" + user_message}],
            task_type="intent", max_tokens=5, timeout=5, fallback="")
        result = (result or "").strip()
        if "操作" in result:
            return "action"
        if "查询" in result:
            return "query"
        return "mixed"
    except Exception:
        return "mixed"


def _filter_tools_for_llm(user_message: str, tools_schema: list) -> list:
    """两阶段路由：LLM 分类意图 → 过滤工具。"""
    if not user_message:
        return tools_schema

    intent = _classify_intent(user_message)

    if intent == "action":
        return [t for t in tools_schema if t["function"]["name"] in _ACTION_TOOLS]
    if intent == "query":
        return [t for t in tools_schema if t["function"]["name"] in _QUERY_TOOLS]
    return tools_schema  # mixed → 全部工具

def function_agent(state: dict) -> dict:
    """带工具的对话入口：LLM 带着工具 schema 选工具 → 执行 → 结果回填 → LLM 总结"""
    user_message = state["user_message"]
    messages = state["messages"]
    request = _current_request.get()  # 只能读到自己请求那份，A/B 并发各拿各的

    tools_schema = get_tools_schema()  # 注册表里全部工具的 schema，给 LLM 挑选
    tools_schema = _filter_tools_for_llm(user_message, tools_schema)  # 两阶段 LLM 分类

    # 构建消息
    chat_messages = [{"role": "system", "content": SYSTEM_PROMPT}]  # system 放工具使用规则
    chat_messages.extend(messages[-5:])  # 最近5条历史
    chat_messages.append({"role": "user", "content": user_message})

    # 第一轮：带工具调用
    try:
        completion = call_llm_with_tools(chat_messages, tools_schema)
        message = completion.choices[0].message

        # 检查是否有工具调用
        if not message.tool_calls:
            return {"response": message.content, "agent_name": "function"}  # 模型没要调工具，直接答

        # 执行工具调用
        for _ in range(MAX_TOOL_ROUNDS):
            # 把助手消息（含 tool_calls）加入历史
            chat_messages.append({
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments
                        }
                    }
                    for tc in message.tool_calls
                ]
            })

            # 执行每个工具
            for tc in message.tool_calls:
                tool_name = tc.function.name
                try:
                    tool_params = json.loads(tc.function.arguments)  # LLM给的参数是JSON字符串
                except json.JSONDecodeError:
                    tool_params = {}  # 解析失败就当空参数往下走

                # 注入 request
                if request:
                    tool_params["request"] = request

                # 执行
                tool_result = execute_tool(tool_name, tool_params)  # 真正干活：查库或写库

                # 结果加入历史
                chat_messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(tool_result, ensure_ascii=False)
                })

            # 再次调用 LLM（不带工具，让 LLM 总结）
            completion = call_llm_with_tools(chat_messages, tools_schema)
            message = completion.choices[0].message

            # 如果没有新的工具调用，返回结果
            if not message.tool_calls:
                return {"response": message.content, "agent_name": "function"}
        # 达到最大轮数
        return {"response": "抱歉，操作未能完成，建议联系人工处理。", "agent_name": "function"}

    except Exception as e:
        log.error("Agent 执行异常", extra={"err": str(e)[:200]})
        return {"response": "抱歉，系统繁忙，请稍后再试。", "agent_name": "function"}  # 对用户只报系统繁忙

def call_llm_with_tools(messages: list, tools: list):
    """带工具的 LLM 调用（走模型路由 smart 档，返回原始 completion）"""
    from app.services.chat.model_router import call_llm_with_tools_router
    return call_llm_with_tools_router(
        messages, tools,
        task_type="function_calling",
        max_tokens=500,
        timeout=15,
    )
