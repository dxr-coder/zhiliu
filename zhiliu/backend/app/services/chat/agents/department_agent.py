"""部门 Agent 工厂"""
from app.services.rag.retriever import hybrid_search
from app.services.chat.stream_ctx import answer_llm, stream_meta
from app.services.chat.agents.function_agent import function_agent

def build_department_agent(department: str, tool_keywords: list[str], system_prompt: str,
                           fallback_msg: str, name: str = None):
    """生成一个部门 agent 函数。参数即该部门的差异化配置，逻辑复用。

    department: KB 检索的部门过滤（如 asset 挂 it 域语料）
    name: 返回给前端的 agent_name（默认同 department；asset 等专项传独立名）
    """
    agent_name = name or department

    def agent(state: dict) -> dict:
        user_message = state["user_message"]

        # 1. 命中工具关键词 → 走 function_agent（LLM 决定调工具还是追问）
        if any(kw in user_message for kw in tool_keywords):
            result = function_agent(state)
            if result.get("response"):
                return {"response": result["response"], "agent_name": agent_name}

        # 2. 查部门知识库（hybrid_search 内部已 rerank）
        hits = hybrid_search(user_message, top_k=3, department=department)
        context = '\n\n'.join([h['content'] for h in hits]) if hits else fallback_msg

        chat_messages = [
            {"role": "system", "content": f"{system_prompt}\n\n参考资料：\n{context}"},
            {"role": "user", "content": user_message}
        ]
        stream_meta(agent_name=agent_name, source="kb", citations=[])
        response = answer_llm(chat_messages, max_tokens=500, fallback=fallback_msg)
        return {"response": response, "agent_name": agent_name}

    return agent
