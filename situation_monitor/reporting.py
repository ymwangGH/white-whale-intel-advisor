"""
报告渲染模块。
生成一份 Markdown 局势内参（面向组织者/决策者）：
  - situation_brief_YYYYMMDD_HHMM.md

章节结构：
  1. 整体态势
  2. 关键人物表态速览（表格）
  3. 情报研判摘要（含内嵌引用叙述）
  4. 各维度研判（5 个地缘政治维度）
  5. 冲突前景展望（三情景）
  6. 与上期相比（Delta）
  7. 信源目录
"""

import logging
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from situation_monitor.config import SituationConfig
from situation_monitor.models import SituationAssessment, SituationSignal

_TREND_LABEL = {
    "escalating":     "⬆ 升级",
    "stable":         "➡ 持平",
    "de-escalating":  "⬇ 降级/缓和",
}


def _ts_display(iso_ts: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return iso_ts


def _file_ts(iso_ts: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        return dt.strftime("%Y%m%d_%H%M")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")


def _signal_type_label(t: str) -> str:
    return {
        "leader_statement":     "国家元首表态",
        "diplomatic_statement": "外交声明",
        "military_report":      "军事报告",
        "ceasefire_signal":     "停火/降级信号",
        "escalation_signal":    "升级信号",
        "official_statement":   "官方声明",
        "hard_indicator":       "硬指标",
    }.get(t, t)


def _render_actor_table(signals: List[SituationSignal]) -> List[str]:
    """
    从信号中提取有 actor_name 的条目，生成关键人物表态速览表格。
    每个 actor 最多取最新 1 条表态。
    """
    actor_latest: dict = {}
    for s in signals:
        if not s.actor_name:
            continue
        if s.actor_name not in actor_latest:
            actor_latest[s.actor_name] = s
        else:
            # 保留较新的
            existing = actor_latest[s.actor_name]
            if s.published_at > existing.published_at:
                actor_latest[s.actor_name] = s

    if not actor_latest:
        return []

    lines = ["## 关键人物表态速览", ""]
    lines.append("| 行为体 | 国家/组织 | 平台 | 核心表态摘要 | 来源时间 |")
    lines.append("|--------|-----------|------|-------------|----------|")
    for actor_name, s in sorted(actor_latest.items(), key=lambda x: x[1].actor_country):
        title_short = s.title[:60] if s.title else s.content[:60]
        pub = s.published_at[:10] if s.published_at not in ("未知", "", None) else "未知"
        platform = s.platform or s.source_name
        country = s.actor_country or "—"
        lines.append(f"| {actor_name} | {country} | {platform} | {title_short} | {pub} |")
    lines.append("")
    return lines


def _render_dimensions(
    assessment: SituationAssessment,
    signal_map: dict,
) -> List[str]:
    lines = ["## 各维度研判", ""]
    for dim in assessment.dimensions:
        trend_d = _TREND_LABEL.get(dim.trend, dim.trend)
        lines.append(f"### {dim.dimension_name} — {trend_d}（信度：{dim.confidence}）")
        lines.append("")
        lines.append(dim.reasoning)
        if dim.evidence_signal_ids:
            refs = []
            for eid in dim.evidence_signal_ids:
                sig = signal_map.get(eid)
                if sig and sig.title:
                    pub = sig.published_at[:10] if sig.published_at not in ("未知", "", None) else "未知"
                    actor_str = f" [{sig.actor_name}]" if sig.actor_name else ""
                    ref_title = sig.title[:70]
                    if sig.url:
                        refs.append(f"- [{ref_title}]({sig.url}){actor_str} — {sig.source_name}，{pub}")
                    else:
                        refs.append(f"- {ref_title}{actor_str} — {sig.source_name}，{pub}")
            if refs:
                lines.append("")
                lines.append("**依据信号：**")
                lines.extend(refs)
        lines.append("")
    return lines


def _render_signal_summary_stats(signals: List[SituationSignal]) -> List[str]:
    """输出信号采集统计（类型分布 + 信源等级）。"""
    if not signals:
        return []
    type_cnt = Counter(_signal_type_label(s.signal_type) for s in signals)
    tier_cnt = Counter(s.source_tier for s in signals)
    lines = [
        "**信号采集统计**  ",
        f"类型分布：{' | '.join(f'{k}×{v}' for k, v in type_cnt.most_common())}  ",
        f"信源等级：{' | '.join(f'{k}×{v}' for k, v in sorted(tier_cnt.items()))}",
        "",
    ]
    return lines


def _render_source_list(signals: List[SituationSignal]) -> List[str]:
    """生成完整信源目录。"""
    if not signals:
        return []
    lines = ["## 信源目录", ""]
    lines.append("| # | 标题 | 行为体 | 来源 | 发布时间 | 信源级别 | 类型 |")
    lines.append("|---|------|--------|------|----------|----------|------|")
    for i, s in enumerate(signals, 1):
        title_cell = f"[{s.title[:50]}]({s.url})" if s.url else s.title[:50]
        pub = s.published_at[:10] if s.published_at not in ("未知", "", None) else "未知"
        actor = s.actor_name or "—"
        lines.append(
            f"| {i} | {title_cell} | {actor} | {s.source_name} "
            f"| {pub} | {s.source_tier} | {_signal_type_label(s.signal_type)} |"
        )
    lines.append("")
    return lines


def render_situation_brief(
    assessment: SituationAssessment,
    signals: List[SituationSignal],
) -> str:
    ts = _ts_display(assessment.timestamp)
    trend_display = _TREND_LABEL.get(assessment.overall_trend, assessment.overall_trend)
    signal_map = {s.signal_id: s for s in signals}

    lines = [
        f"# 中东局势内参 — {ts}",
        "",
        f"**整体态势：{trend_display}**",
        "",
    ]

    # 信号统计概览
    lines += _render_signal_summary_stats(signals)

    # 关键人物表态速览
    lines += _render_actor_table(signals)

    # 情报研判摘要（含内嵌引用叙述）
    if assessment.situation_summary:
        lines += [
            "## 情报研判摘要",
            "",
            assessment.situation_summary,
            "",
        ]

    # 各维度研判
    lines += _render_dimensions(assessment, signal_map)

    # 冲突前景展望（三情景）
    if assessment.conflict_outlook:
        lines += [
            "## 冲突前景展望",
            "",
            assessment.conflict_outlook,
            "",
        ]

    # 各方核心立场一览
    if assessment.key_actor_positions:
        lines += [
            "## 各方核心立场",
            "",
            assessment.key_actor_positions,
            "",
        ]

    # Delta：与上期相比
    if assessment.delta_summary and assessment.delta_summary not in (
        "初始基准，无历史对比", ""
    ):
        lines += [
            "## 与上期相比",
            "",
            assessment.delta_summary,
            "",
        ]

    # 信源目录
    lines += _render_source_list(signals)

    lines += [
        "---",
        f"*本报告由 situation_monitor 自动生成，基于 {len(signals)} 条采集信号。"
        "所有研判结论为模型辅助分析，不构成最终决策依据，请结合官方信源综合研判。*",
    ]
    return "\n".join(lines)


def save_reports(
    cfg: SituationConfig,
    assessment: SituationAssessment,
    signals: List[SituationSignal],
    logger: Optional[logging.Logger] = None,
) -> Path:
    """
    生成并保存局势内参报告。

    返回：brief_path（单一报告路径）
    """
    log = logger or logging.getLogger(__name__)
    cfg.ensure_dirs()
    ts_str = _file_ts(assessment.timestamp)

    brief_path = cfg.REPORT_DIR / f"situation_brief_{ts_str}.md"
    brief_md = render_situation_brief(assessment, signals)
    brief_path.write_text(brief_md, encoding="utf-8")
    log.info("局势内参已生成: %s", brief_path.name)
    return brief_path


__all__ = ["render_situation_brief", "save_reports"]
