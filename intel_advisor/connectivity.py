from typing import Tuple

import requests

from intel_advisor.config import AppConfig
from intel_advisor.llm_factory import create_chat_llm
from intel_advisor.mcp_search_client import McpSearchClient


def test_compatible_http(cfg: AppConfig) -> Tuple[bool, str]:
    url = f"{cfg.COMPATIBLE_BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {cfg.DASHSCOPE_API_KEY}",
    }
    payload = {
        "model": cfg.CHAT_MODEL_NAME,
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "请只回复：pong"},
        ],
        "temperature": 0,
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=cfg.REQUEST_TIMEOUT)
        status = resp.status_code
        body = resp.text[:300]
        if status == 200:
            return True, f"HTTP 测试通过，status={status}，返回片段: {body}"
        return False, f"HTTP 测试失败，status={status}，返回片段: {body}"
    except Exception as e:
        return False, f"HTTP 测试异常: {type(e).__name__}: {e}"


def test_langchain_llm(cfg: AppConfig) -> Tuple[bool, str]:
    try:
        llm = create_chat_llm(cfg)
        resp = llm.invoke("请只回复：pong")
        text = (getattr(resp, "content", "") or "").strip()
        return True, f"LangChain 测试通过，模型返回: {text[:120]}"
    except Exception as e:
        return False, f"LangChain 测试异常: {type(e).__name__}: {e}"


def test_mcp_search() -> Tuple[bool, str]:
    client = McpSearchClient.from_env(timeout_sec=45)
    if not client or not client.enabled:
        return False, 'MCP_SEARCH_COMMAND 未配置或为空。示例：set MCP_SEARCH_COMMAND=python tools\\google_news_mcp_bridge.py --query "{query}" --limit {limit}'
    try:
        items = client.search(query="UAE Dubai airport", limit=3)
        if not items:
            return False, "MCP 检索返回 0 条结果，可能是 uvx/google-news-trends-mcp 未安装或网络异常。"
        sample = items[0]
        msg = f"检索到 {len(items)} 条，首条: {sample.title[:40]}..."
        return True, msg
    except Exception as e:
        return False, f"MCP 检索异常: {type(e).__name__}: {e}"


__all__ = ["test_compatible_http", "test_langchain_llm", "test_mcp_search"]
