# 架构与流程说明

## 核心模块

- `intel_advisor/main.py`：CLI 入口，编排三步流程
- `intel_advisor/config.py`：配置与路径管理
- `intel_advisor/extractor.py`：LLM 抽取原子声明
- `intel_advisor/official_retriever.py`：官方证据检索（MCP / HTTP / 本地缓存）
- `intel_advisor/advisory_pipeline.py`：主流程编排
- `intel_advisor/reporting.py`：Q&A 与简报渲染

## 数据流

1. 读取 `resources/data/processed/*.csv`
2. 清洗低价值消息，分块送入抽取器
3. 生成原子声明（JSONL）
4. 对关键主题执行官方先行检索
5. 合并官方证据与群聊证据，得到裁决结果（JSONL）
6. 生成 markdown 报告（Q&A + 简报）

## 可配置项

- `DASHSCOPE_API_KEY`：LLM 调用必需
- `MCP_SEARCH_COMMAND`：MCP 新闻检索命令
- `OFFICIAL_SEARCH_ENDPOINT`：可选 HTTP 检索回退通道
- `OFFICIAL_WHITELIST_STRICT`：是否启用严格白名单
- `ADVISORY_RESOURCES_DIR`：可选资源目录覆盖

## 输出目录约定

- `resources/output/evidence/`：中间 JSONL 产物
- `resources/output/reports/`：最终报告
- `resources/output/logs/`：运行日志
