# 工具脚本目录说明

- `google_news_mcp_bridge.py`：MCP 新闻检索桥接（供 MCP_SEARCH_COMMAND 调用）。
- `collectors/im_wechat/`：群聊采集脚本（复制导出、UI 抓取）。

推荐调用方式：

- `python tools/google_news_mcp_bridge.py --query "..." --limit 5`
- `python tools/collectors/im_wechat/copy_export.py`
