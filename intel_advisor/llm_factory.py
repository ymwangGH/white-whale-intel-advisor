from intel_advisor.config import AppConfig


def create_chat_llm(cfg: AppConfig):
    """
    使用 DashScope OpenAI 兼容端点创建聊天模型客户端。
    """
    try:
        from langchain_openai import ChatOpenAI
    except Exception as e:
        raise ImportError(
            "缺少依赖 langchain-openai，请先执行: pip install -r requirements.txt"
        ) from e

    return ChatOpenAI(
        model=cfg.CHAT_MODEL_NAME,
        api_key=cfg.DASHSCOPE_API_KEY,
        base_url=cfg.COMPATIBLE_BASE_URL,
        temperature=cfg.TEMPERATURE,
        timeout=cfg.REQUEST_TIMEOUT,
    )
