"""
多源信号采集器。
并发调用五路信源：
  1. MCP（Google News）
  2. Grok X 搜索（官方账号定向追踪）
  3. Grok Web 搜索
  4. Truth Social RSS（Trump 中东表态）
  5. 地缘政治硬指标（Brent 原油 + ILS 汇率）
合并去重后输出 List[SituationSignal]。
"""

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from situation_monitor.config import SituationConfig
from situation_monitor.grok_client import GrokClient
from situation_monitor.hard_indicators import collect_hard_indicators
from situation_monitor.models import SituationSignal
from situation_monitor.truth_social_client import fetch_trump_truth_social

try:
    from intel_advisor.mcp_search_client import McpSearchClient
except ImportError:
    McpSearchClient = None  # type: ignore


def _auto_mcp_command(cfg: SituationConfig) -> str:
    """MCP_SEARCH_COMMAND 未配置时，自动定位项目内 google_news_mcp_bridge.py。"""
    bridge = cfg.RESOURCES_DIR.parent.parent / "tools" / "google_news_mcp_bridge.py"
    if bridge.exists():
        # 用双引号包裹路径，兼容含空格的路径；{query}/{limit} 由 McpSearchClient 替换
        return f'python "{bridge}" --query "{{query}}" --limit {{limit}}'
    return ""


def _load_topics(resources_dir: Path) -> List[Dict]:
    topics_path = resources_dir / "situation_topics.json"
    if not topics_path.exists():
        return []
    try:
        with open(topics_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("topics", [])
    except Exception:
        return []


def _make_signal_id(title: str, url: str) -> str:
    return hashlib.md5(f"{title}|{url}".encode("utf-8")).hexdigest()[:16]


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _from_date_str(lookback_hours: int) -> str:
    dt = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _mcp_to_signals(
    mcp_client,
    queries: List[str],
    topic_label: str = "",
    limit_per_query: int = 5,
    logger: Optional[logging.Logger] = None,
) -> List[SituationSignal]:
    import time
    log = logger or logging.getLogger(__name__)
    signals: List[SituationSignal] = []
    total = len(queries)
    for idx, q in enumerate(queries, 1):
        t0 = time.time()
        log.info("  MCP [%s] 查询 %d/%d: %s", topic_label, idx, total, q[:80])
        try:
            items = mcp_client.search(q, limit=limit_per_query)
            elapsed = time.time() - t0
            log.info(
                "  MCP [%s] 查询 %d/%d 完成 | 耗时=%.1fs | 返回=%d 条",
                topic_label, idx, total, elapsed, len(items)
            )
        except Exception as exc:
            elapsed = time.time() - t0
            log.warning(
                "  MCP [%s] 查询 %d/%d 失败 | 耗时=%.1fs | 错误: %s",
                topic_label, idx, total, elapsed, exc
            )
            continue
        for item in items:
            sid = _make_signal_id(item.title, item.url)
            signals.append(
                SituationSignal(
                    signal_id=sid,
                    title=item.title,
                    url=item.url,
                    content=item.snippet,
                    published_at=item.published_at or _now_utc(),
                    source_tier="T3",
                    signal_type="official_statement",
                    trust_level="unconfirmed",
                    source_name="Google News MCP",
                )
            )
    log.info("MCP [%s] 全部查询完成，共 %d 条原始信号", topic_label, len(signals))
    return signals


def _dedup(signals: List[SituationSignal]) -> List[SituationSignal]:
    seen: set = set()
    out: List[SituationSignal] = []
    for s in signals:
        key = s.signal_id if s.signal_id else _make_signal_id(s.title, s.url)
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def _log_signal_summary(signals: List[SituationSignal], logger: logging.Logger) -> None:
    from collections import Counter
    type_cnt = Counter(s.signal_type for s in signals)
    tier_cnt = Counter(s.source_tier for s in signals)
    logger.info(
        "信号类型分布: %s",
        " | ".join(f"{k}={v}" for k, v in type_cnt.most_common())
    )
    logger.info(
        "信号来源分级: %s",
        " | ".join(f"{k}={v}" for k, v in sorted(tier_cnt.items()))
    )


def _filter_topics(
    all_topics: List[Dict], selected_ids: Optional[List[str]]
) -> List[Dict]:
    if not selected_ids:
        return all_topics
    return [t for t in all_topics if t.get("id") in selected_ids]


class SituationCollector:
    def __init__(self, cfg: SituationConfig, logger: Optional[logging.Logger] = None):
        self.cfg = cfg
        self.logger = logger or logging.getLogger(__name__)
        self._grok = GrokClient(cfg, self.logger) if cfg.grok_enabled else None
        # MCP 每条查询实测需要 30-50s（冷启动 + Google News 请求），
        # 默认 timeout_sec=30 会被静默截断，此处显式传入 90s 单次超时。
        # MCP_SEARCH_COMMAND 未配置时自动发现项目内桥接脚本。
        _mcp_cmd = cfg.MCP_SEARCH_COMMAND or _auto_mcp_command(cfg)
        self._mcp = (
            McpSearchClient(_mcp_cmd, timeout_sec=90)
            if McpSearchClient and _mcp_cmd
            else None
        )
        self._topics = _load_topics(cfg.RESOURCES_DIR)

    def _collect_mcp(
        self, topic: Dict, lookback_hours: int
    ) -> List[SituationSignal]:
        if not self._mcp:
            return []
        label = topic.get("label", topic.get("id", ""))
        queries = (topic.get("queries") or {}).get("news", [])
        self.logger.info("[MCP] 开始采集主题「%s」，共 %d 条查询", label, len(queries))
        return _mcp_to_signals(self._mcp, queries, topic_label=label, logger=self.logger)

    def _collect_grok_x(
        self, topic: Dict, lookback_hours: int
    ) -> List[SituationSignal]:
        import time
        if not self._grok:
            return []
        label = topic.get("label", topic.get("id", ""))
        queries = (topic.get("queries") or {}).get("x_search", [])
        # 从主题配置中读取官方账号白名单，传入 Grok 做前置过滤
        allowed_handles: Optional[List[str]] = topic.get("allowed_handles") or None
        from_date = _from_date_str(lookback_hours)
        signals: List[SituationSignal] = []
        total = len(queries)
        for idx, q in enumerate(queries, 1):
            self.logger.info("  Grok X [%s] 查询 %d/%d: %s", label, idx, total, q[:60])
            t0 = time.time()
            new_sigs = self._grok.search_x(
                q, from_date=from_date, allowed_handles=allowed_handles
            )
            self.logger.info(
                "  Grok X [%s] 查询 %d/%d 完成 | 耗时=%.1fs | 返回=%d 条",
                label, idx, total, time.time() - t0, len(new_sigs)
            )
            signals.extend(new_sigs)
        return signals

    def _collect_grok_web(self, topic: Dict) -> List[SituationSignal]:
        import time
        if not self._grok:
            return []
        label = topic.get("label", topic.get("id", ""))
        queries = (topic.get("queries") or {}).get("news", [])[:2]
        signals: List[SituationSignal] = []
        total = len(queries)
        for idx, q in enumerate(queries, 1):
            self.logger.info("  Grok Web [%s] 查询 %d/%d: %s", label, idx, total, q[:60])
            t0 = time.time()
            new_sigs = self._grok.search_web(q)
            self.logger.info(
                "  Grok Web [%s] 查询 %d/%d 完成 | 耗时=%.1fs | 返回=%d 条",
                label, idx, total, time.time() - t0, len(new_sigs)
            )
            signals.extend(new_sigs)
        return signals

    def collect(
        self,
        topic_ids: Optional[List[str]] = None,
        lookback_hours: int = 24,
        use_grok: bool = True,
    ) -> List[SituationSignal]:
        import time
        topics = _filter_topics(self._topics, topic_ids)
        if not topics:
            self.logger.warning("无有效监测主题，采集中止")
            return []

        mcp_ok = bool(self._mcp)
        grok_ok = use_grok and bool(self._grok)
        self.logger.info(
            "采集配置 | 主题数=%d | MCP=%s | Grok=%s | TruthSocial=启用 | 硬指标=启用",
            len(topics), "启用" if mcp_ok else "禁用", "启用" if grok_ok else "禁用",
        )

        all_signals: List[SituationSignal] = []
        tasks: List[tuple] = []

        # 每个 MCP 任务可能包含多条串行查询，超时 = 查询数 × 单次超时 + 余量
        with ThreadPoolExecutor(max_workers=10) as executor:
            for topic in topics:
                label = topic.get("label", topic.get("id", ""))
                news_queries = (topic.get("queries") or {}).get("news", [])
                mcp_timeout = len(news_queries) * self.cfg.REQUEST_TIMEOUT + 60

                tasks.append((
                    f"MCP[{label}]",
                    executor.submit(self._collect_mcp, topic, lookback_hours),
                    mcp_timeout,
                ))
                if grok_ok:
                    x_queries = (topic.get("queries") or {}).get("x_search", [])
                    grok_timeout = len(x_queries) * self.cfg.REQUEST_TIMEOUT + 60
                    tasks.append((
                        f"Grok-X[{label}]",
                        executor.submit(self._collect_grok_x, topic, lookback_hours),
                        grok_timeout,
                    ))
                    tasks.append((
                        f"Grok-Web[{label}]",
                        executor.submit(self._collect_grok_web, topic),
                        grok_timeout,
                    ))

            # Trump Truth Social（RSS 主路 + Grok 降级，透传 grok_client）
            tasks.append((
                "TruthSocial[Trump]",
                executor.submit(
                    fetch_trump_truth_social,
                    20,
                    self.logger,
                    self.cfg.REQUEST_TIMEOUT,
                    self._grok if (use_grok and self._grok) else None,
                ),
                self.cfg.REQUEST_TIMEOUT + 30,
            ))

            # 地缘政治硬指标（Brent 原油 + ILS）
            tasks.append((
                "硬指标[Brent+ILS]",
                executor.submit(collect_hard_indicators, self.cfg, self.logger),
                60,
            ))

            self.logger.info("共提交 %d 个采集任务，等待完成...", len(tasks))
            for label, future, timeout in tasks:
                t0 = time.time()
                try:
                    result = future.result(timeout=timeout)
                    elapsed = time.time() - t0
                    all_signals.extend(result)
                    self.logger.info(
                        "  [完成] %-30s | 耗时=%.1fs | 信号=%d 条",
                        label, elapsed, len(result)
                    )
                except Exception as exc:
                    elapsed = time.time() - t0
                    self.logger.warning(
                        "  [失败] %-30s | 耗时=%.1fs | 错误: %s",
                        label, elapsed, exc
                    )

        deduped = _dedup(all_signals)
        self.logger.info(
            "信号采集汇总 | 原始=%d | 去重后=%d | 丢弃=%d",
            len(all_signals), len(deduped), len(all_signals) - len(deduped)
        )
        _log_signal_summary(deduped, self.logger)
        return deduped


__all__ = ["SituationCollector"]
