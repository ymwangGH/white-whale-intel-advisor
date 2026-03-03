# White Whale Intel Advisor

面向志愿者协作的“滞留旅客资讯生成”项目。  
目标是把分散在群聊中的信息与官方信源进行交叉核验，输出结构化、可执行的 Q&A 资讯。

## 项目背景

在地缘冲突等突发事件期间，旅客往往面临航班取消、住宿延期、路线变化和安全风险。  
志愿者群需要快速整理信息，但纯人工整理成本高、时效压力大。本项目用于：

- 汇总群聊信息并提取可核验事实
- 优先检索官方新闻与公告
- 给出“成立 / 部分成立 / 待核实”结论与行动建议
- 统一生成 Q&A 与简报，降低沟通成本

## 快速开始

1. 安装依赖

```bash
pip install -r requirements.txt
```

2. 配置环境变量（Windows PowerShell）

```powershell
$env:DASHSCOPE_API_KEY="sk-xxx"
$env:MCP_SEARCH_COMMAND='python tools\google_news_mcp_bridge.py --query "{query}" --limit {limit}'
```

3. 首次使用 MCP（若使用 `google-news-trends-mcp`）

```bash
playwright install chromium
```

4. 连通性测试

```bash
python -m intel_advisor.main test-mcp
python -m intel_advisor.main test-conn
```

5. 运行主流程

```bash
python -m intel_advisor.main advisory --csv-dir "intel_advisor/resources/data/processed" --glob "*.csv"
```

## 目录结构

- `intel_advisor/`：核心代码（配置、抽取、检索、裁决、报告、CLI）
- `intel_advisor/resources/`
  - `data/`：输入数据
  - `output/`：运行产物（日志、证据、报告等）
  - `official_sources.json`：官方来源配置
- `tools/`：工具脚本（MCP 桥接、微信采集）

## 主要流程（新闻先行）

1. `extract`：从群聊消息提取原子事实声明  
2. `judge`：先抓官方新闻基线，再与群聊证据交叉验证，输出信度与裁决  
3. `report`：按固定模板渲染 Q&A 与简报

对应命令：

- `python -m intel_advisor.main advisory-extract`
- `python -m intel_advisor.main advisory-judge`
- `python -m intel_advisor.main advisory-report`

## 协作建议

- 优先提交代码与文档，不提交 `resources/output/` 运行产物
- 涉及群聊数据时先做脱敏，避免直接上传隐私信息
- 变更检索策略时，附上一次 `test-mcp` 与样例输出说明

## 许可证

本项目采用 `MIT License`，详见 `LICENSE`。