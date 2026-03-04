import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _safe_str(v: Any) -> str:
    return str(v or "").strip()


def _parse_published_at(raw: Any) -> str:
    """统一处理各种发布时间格式，返回 ISO-8601 字符串或空字符串。
    - publish_date: ISO 字符串，如 '2026-03-02 14:30:00+00:00'
    - time: Unix 时间戳（整数）或字符串
    - pubDate / publishedAt: RSS/JSON 常见格式
    """
    if not raw:
        return ""
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(raw, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            return ""
    s = str(raw).strip()
    if not s or s.lower() in ("none", "null", "未知"):
        return ""
    # 去掉 Python datetime str 里的微秒和时区表示，规整为 ISO 格式
    for fmt in (
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S",
        "%a, %d %b %Y %H:%M:%S %z",
        "%a, %d %b %Y %H:%M:%S %Z",
    ):
        try:
            dt = datetime.strptime(s[:25], fmt[:len(s[:25])]) if len(fmt) > len(s[:25]) else datetime.strptime(s[:len(fmt)], fmt)
            if dt.tzinfo:
                dt = dt.astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            continue
    # 兜底：如果字符串里包含年份就直接返回（可读性优先）
    if re.search(r"\d{4}", s):
        return s[:32]
    return ""


def _extract_items_from_payload(payload: Any) -> List[Dict[str, str]]:
    if isinstance(payload, dict):
        if isinstance(payload.get("items"), list):
            src = payload["items"]
        elif isinstance(payload.get("news"), list):
            src = payload["news"]
        elif isinstance(payload.get("articles"), list):
            src = payload["articles"]
        else:
            src = [payload]
    elif isinstance(payload, list):
        src = payload
    else:
        return []

    results: List[Dict[str, str]] = []
    for it in src:
        if not isinstance(it, dict):
            continue
        url = _safe_str(it.get("url") or it.get("link"))
        title = _safe_str(it.get("title") or it.get("headline"))
        snippet = _safe_str(
            it.get("snippet")
            or it.get("summary")
            or it.get("description")
            or it.get("content")
        )
        published_at = (
            _parse_published_at(it.get("publish_date"))      # ArticleOut (google_news_trends_mcp)
            or _parse_published_at(it.get("time"))           # TrendingTermArticleOut (unix ts or str)
            or _parse_published_at(it.get("published_at"))   # 通用
            or _parse_published_at(it.get("publishedAt"))    # camelCase
            or _parse_published_at(it.get("pubDate"))        # RSS
            or "未知"
        )
        if not url and not title:
            continue
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": snippet,
                "published_at": published_at,
            }
        )
    return results


def _extract_json_candidates(text: str) -> List[Any]:
    candidates: List[Any] = []
    raw = text.strip()
    if not raw:
        return candidates

    try:
        candidates.append(json.loads(raw))
    except Exception:
        pass

    code_block_matches = re.findall(r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.S | re.I)
    for m in code_block_matches:
        try:
            candidates.append(json.loads(m))
        except Exception:
            continue

    object_matches = re.findall(r"(\{[\s\S]*\})", raw)
    for m in object_matches[:3]:
        try:
            candidates.append(json.loads(m))
        except Exception:
            continue
    return candidates


def _normalize_mcp_content(call_result: Any) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    content = getattr(call_result, "content", None)
    if not isinstance(content, list):
        return items

    for block in content:
        text = ""
        if hasattr(block, "text"):
            text = _safe_str(getattr(block, "text"))
        elif isinstance(block, dict):
            text = _safe_str(block.get("text"))

        if text:
            payloads = _extract_json_candidates(text)
            for p in payloads:
                items.extend(_extract_items_from_payload(p))
            if not payloads:
                # 最弱兜底：从纯文本提 URL
                urls = re.findall(r"https?://[^\s)]+", text)
                for u in urls[:5]:
                    items.append(
                        {
                            "title": "",
                            "url": u,
                            "snippet": text[:200],
                            "published_at": "未知",
                        }
                    )

        if hasattr(block, "data"):
            items.extend(_extract_items_from_payload(getattr(block, "data")))
        elif isinstance(block, dict) and "data" in block:
            items.extend(_extract_items_from_payload(block.get("data")))
    return items


def _build_tool_args(tool_schema: Dict[str, Any], query: str, limit: int) -> Dict[str, Any]:
    props = ((tool_schema or {}).get("inputSchema", {}) or {}).get("properties", {}) or {}
    args: Dict[str, Any] = {}
    for key in props:
        lk = key.lower()
        if lk in {"keyword", "query", "q", "search", "search_query", "topic"}:
            args[key] = query
        elif lk in {"limit", "max_results", "count", "top_n", "n"}:
            args[key] = limit
        elif lk in {"hours", "lookback_hours", "time_window_hours"}:
            args[key] = 24
        elif lk in {"language", "lang"}:
            args[key] = "en"
    return args


def _get_server_params() -> StdioServerParameters:
    """优先使用本地安装的 google_news_trends_mcp（快速、无 uvx 冷启动），否则回退 uvx。
    设置环境变量 USE_LOCAL_MCP=0 可强制走 uvx 隔离环境。"""
    use_local = os.getenv("USE_LOCAL_MCP", "1").strip().lower() not in ("0", "false", "no")
    if use_local:
        try:
            import google_news_trends_mcp  # noqa: F401
            return StdioServerParameters(
                command=sys.executable,
                args=["-m", "google_news_trends_mcp"],
                env=None,
            )
        except ImportError:
            pass
    server_version = (os.getenv("MCP_GOOGLE_NEWS_MCP_VERSION", "latest") or "latest").strip()
    fastmcp_version = (os.getenv("MCP_GOOGLE_NEWS_FASTMCP_VERSION", "") or "").strip()
    uvx_args: List[str] = []
    if fastmcp_version:
        prefix = "==" if fastmcp_version[0].isalnum() else ""
        uvx_args.extend(["--with", f"fastmcp{prefix}{fastmcp_version}"])
    else:
        uvx_args.extend(["--with", "fastmcp<3"])
    uvx_args.append(f"google-news-trends-mcp@{server_version}")
    return StdioServerParameters(
        command="uvx",
        args=uvx_args,
        env=None,
    )


async def _run(query: str, limit: int) -> List[Dict[str, str]]:
    server_params = _get_server_params()

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools_resp = await session.list_tools()
            tools = getattr(tools_resp, "tools", []) or []

            if not tools:
                return []

            preferred = [
                "get_news_by_keyword",
                "search_news",
                "get_top_news",
                "get_news",
            ]
            tool_name = ""
            tool_schema: Dict[str, Any] = {}
            name_map = {getattr(t, "name", ""): t for t in tools}
            for n in preferred:
                if n in name_map:
                    tool_name = n
                    tool_schema = name_map[n].model_dump() if hasattr(name_map[n], "model_dump") else {}
                    break
            if not tool_name:
                first = tools[0]
                tool_name = getattr(first, "name", "")
                tool_schema = first.model_dump() if hasattr(first, "model_dump") else {}
            if not tool_name:
                return []

            call_args = _build_tool_args(tool_schema, query=query, limit=limit)
            result = await session.call_tool(tool_name, arguments=call_args)
            return _normalize_mcp_content(result)


def main() -> None:
    parser = argparse.ArgumentParser(description="google-news-trends-mcp 桥接脚本")
    parser.add_argument("--query", required=True, type=str, help="检索关键词")
    parser.add_argument("--limit", default=5, type=int, help="最多返回条数")
    args = parser.parse_args()

    try:
        items = asyncio.run(_run(query=args.query, limit=max(1, min(args.limit, 20))))
    except Exception as e:
        print(f"MCP bridge error: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(2)

    # 去重并裁剪
    seen = set()
    out: List[Dict[str, str]] = []
    for it in items:
        key = (_safe_str(it.get("title")), _safe_str(it.get("url")))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "title": _safe_str(it.get("title")),
                "url": _safe_str(it.get("url")),
                "snippet": _safe_str(it.get("snippet")),
                "published_at": it.get("published_at") or "未知",
            }
        )
        if len(out) >= max(1, min(args.limit, 20)):
            break

    print(json.dumps({"items": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
