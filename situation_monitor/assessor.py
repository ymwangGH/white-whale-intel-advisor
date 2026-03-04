"""
局势研判模块。
单路 LLM 对 5 个地缘政治维度进行结构化分析，输出 SituationAssessment。
支持 Delta Analysis：若提供上期评估快照，Prompt 中附加历史对比要求。
"""

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import List, Optional

from situation_monitor.config import SituationConfig
from situation_monitor.models import (
    CONFIDENCE_VALUES,
    TREND_VALUES,
    SituationAssessment,
    SituationDimension,
    SituationSignal,
)

_DIMENSIONS = [
    ("军事冲突烈度",    "空袭/交火/导弹袭击的频率与强度趋势，是否在升级或降温；关注具体军事事件"),
    ("外交停火进程",    "各方停火谈判渠道、提案、前提条件及接受意愿；注意官方措辞的变化"),
    ("大国博弈与介入",  "美、俄、中的姿态与施压方向；关注声明变化、外交接触与安理会动态"),
    ("伊朗核与制裁动态","核进程（浓缩铀丰度/IAEA检查）、制裁加码/解除信号、美伊谈判通道"),
    ("地区外溢与次级战场","胡塞武装、黎巴嫩、伊拉克民兵等次级战线的动态；对地区稳定的连带影响"),
]

_SYSTEM_PROMPT = """你是一名专业的地缘政治与战略情报分析师，为政策级决策者（外交分析师、应急指挥官）提供中东局势研判简报。

分析框架与纪律：
1. 【明确判断】每个维度必须给出旗帜鲜明的方向性结论（escalating / stable / de-escalating）。若使用"可能""或许"等虚词，必须立即附具体依据，否则改用有把握的表述。
2. 【强制归因】每项判断必须明确归因到具体发言人或信源。引用格式：「[发言人/媒体名]（[日期]）：[核心原话或事件摘要]」。无直接证据时须明确写"无直接证据，基于[X]推断"。
3. 【区分信源质量】T1/TruthSocial-T1 = 国家元首直接表态，权重最高；T2 = 权威媒体；T3 = 一般新闻；X-verified = 官方账号帖文。
4. 【情报纪律】严禁精确概率估计（如"60%概率停火"）；使用趋势方向 + 信度等级（高/中/低）。
5. 【situation_summary 要求】必须输出一段 350-500 字的中文总结叙述：
   - 第一句：直接给出当前整体局势的一句话判断
   - 分段援引各维度关键判断，每条必须内嵌【来源：[发言人/媒体]，[日期]】
   - 最后一段：给出 2-3 条具体的政策/行动建议（面向决策者，而非旅客）"""

_OUTPUT_SCHEMA = """请以 JSON 格式输出，结构如下：
{
  "overall_trend": "<escalating|stable|de-escalating>",
  "delta_summary": "<与上期相比的关键变化摘要，若无历史基准则填'初始基准，无历史对比'>",
  "conflict_outlook": "<冲突走向前景：给出乐观（停火可能）/基准（维持现状）/悲观（进一步升级）三种情景的简短描述，每种情景附触发条件>",
  "key_actor_positions": "<各方核心立场一句话汇总，格式：'[行为体]：[当前立场/表态核心，含来源+日期]'，每行一个行为体，覆盖美/伊/以/俄/中/UN>",
  "situation_summary": "<350-500字中文总结叙述，每个关键判断内嵌【来源：[发言人/媒体]，[日期]】，结尾含2-3条政策建议>",
  "dimensions": [
    {
      "dimension_name": "<维度名称，须与研判维度列表完全一致>",
      "trend": "<escalating|stable|de-escalating>",
      "confidence": "<高|中|低>",
      "reasoning": "<150-250字研判，每个核心判断必须引用至少1条具体信源（发言人名称+时间），禁止空泛推断>",
      "evidence_signal_ids": ["<本维度最相关的信号ID，最多3个>"]
    }
  ]
}"""


def _build_signals_context(signals: List[SituationSignal], max_signals: int = 40) -> str:
    if not signals:
        return "暂无采集到的外部信号。"
    lines = []
    # 优先级：国家元首表态 > 停火/升级信号 > 外交声明 > 军事报告 > 官方声明 > 硬指标
    priority_order = [
        "leader_statement",
        "ceasefire_signal",
        "escalation_signal",
        "diplomatic_statement",
        "military_report",
        "official_statement",
        "hard_indicator",
    ]
    sorted_signals = sorted(
        signals,
        key=lambda s: (
            priority_order.index(s.signal_type) if s.signal_type in priority_order else 99,
            0 if s.source_tier in ("T1", "TruthSocial-T1", "T2", "X-verified") else 1,
        ),
    )
    for i, s in enumerate(sorted_signals[:max_signals]):
        parts = [
            f"[{i+1}][ID:{s.signal_id}]"
            f"[来源:{s.source_name}][级别:{s.source_tier}][类型:{s.signal_type}]"
        ]
        # 行为者信息（对研判归因至关重要）
        if s.actor_name:
            actor_info = s.actor_name
            if s.actor_country:
                actor_info += f"（{s.actor_country}）"
            if s.platform:
                actor_info += f" via {s.platform}"
            parts.append(f"发言人/行为体：{actor_info}")
        if s.published_at and s.published_at not in ("未知", ""):
            parts.append(f"发布时间：{s.published_at}")
        if s.title:
            parts.append(f"标题：{s.title}")
        if s.content:
            snippet = s.content[:400].replace("\n", " ")
            parts.append(f"内容摘要：{snippet}")
        if s.url:
            parts.append(f"URL：{s.url}")
        lines.append("\n  ".join(parts))
    return "\n\n".join(lines)


def _build_delta_context(prev: Optional[SituationAssessment]) -> str:
    if not prev:
        return ""
    lines = [
        f"=== 历史基准（{prev.timestamp}）===",
        f"上期整体趋势：{prev.overall_trend}",
        f"上期领空前景：{prev.airspace_outlook[:200] if prev.airspace_outlook else '无'}",
    ]
    for dim in prev.dimensions:
        lines.append(
            f"上期[{dim.dimension_name}]：{dim.trend}（信度：{dim.confidence}）"
            f" — {dim.reasoning[:100]}"
        )
    return "\n".join(lines)


def _sanitize_trend(v: str) -> str:
    return v if v in TREND_VALUES else "stable"


def _sanitize_confidence(v: str) -> str:
    return v if v in CONFIDENCE_VALUES else "低"


def _parse_assessment(
    raw_json: str,
    signals: List[SituationSignal],
    prev: Optional[SituationAssessment],
    assessment_id: str,
    timestamp: str,
) -> SituationAssessment:
    try:
        start = raw_json.find("{")
        end = raw_json.rfind("}") + 1
        if start < 0 or end <= start:
            raise ValueError("未找到 JSON 对象")
        data = json.loads(raw_json[start:end])
    except Exception:
        data = {}

    valid_ids = {s.signal_id for s in signals}
    dimensions: List[SituationDimension] = []
    for dim_raw in data.get("dimensions", []) or []:
        if not isinstance(dim_raw, dict):
            continue
        ev_ids = [
            eid for eid in (dim_raw.get("evidence_signal_ids") or [])
            if eid in valid_ids
        ]
        dimensions.append(
            SituationDimension(
                dimension_name=str(dim_raw.get("dimension_name", "未知维度")),
                trend=_sanitize_trend(str(dim_raw.get("trend", "stable"))),
                confidence=_sanitize_confidence(str(dim_raw.get("confidence", "低"))),
                reasoning=str(dim_raw.get("reasoning", ""))[:300],
                evidence_signal_ids=ev_ids[:3],
            )
        )

    return SituationAssessment(
        assessment_id=assessment_id,
        timestamp=timestamp,
        prev_snapshot_id=prev.assessment_id if prev else "",
        delta_summary=str(data.get("delta_summary", "初始基准，无历史对比"))[:500],
        dimensions=dimensions,
        overall_trend=_sanitize_trend(str(data.get("overall_trend", "stable"))),
        situation_summary=str(data.get("situation_summary", ""))[:2000],
        conflict_outlook=str(data.get("conflict_outlook", ""))[:1200],
        key_actor_positions=str(data.get("key_actor_positions", ""))[:1500],
    )


class SituationAssessor:
    def __init__(self, cfg: SituationConfig, logger: Optional[logging.Logger] = None):
        self.cfg = cfg
        self.logger = logger or logging.getLogger(__name__)
        self._llm = self._build_llm()

    def _build_llm(self):
        try:
            from langchain_openai import ChatOpenAI
            return ChatOpenAI(
                model=self.cfg.CHAT_MODEL_NAME,
                api_key=self.cfg.DASHSCOPE_API_KEY,
                base_url=self.cfg.COMPATIBLE_BASE_URL,
                temperature=self.cfg.TEMPERATURE,
                timeout=self.cfg.REQUEST_TIMEOUT,
            )
        except Exception as exc:
            self.logger.error("LLM 初始化失败: %s", exc)
            return None

    def assess(
        self,
        signals: List[SituationSignal],
        prev: Optional[SituationAssessment] = None,
    ) -> SituationAssessment:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        assessment_id = hashlib.md5(timestamp.encode()).hexdigest()[:12]

        if not self._llm:
            self.logger.error("LLM 不可用，返回空研判结果")
            return SituationAssessment(
                assessment_id=assessment_id,
                timestamp=timestamp,
                prev_snapshot_id=prev.assessment_id if prev else "",
                delta_summary="LLM 不可用，无法完成研判",
                situation_summary="LLM 不可用，无法生成研判摘要。",
            )

        signals_ctx = _build_signals_context(signals)
        delta_ctx = _build_delta_context(prev)
        dimensions_desc = "\n".join(
            f"  - {name}：{desc}" for name, desc in _DIMENSIONS
        )

        user_prompt_parts = [
            "以下是采集到的最新情报信号：",
            "---",
            signals_ctx,
            "---",
        ]
        if delta_ctx:
            user_prompt_parts += [
                "以下是上一期的研判基准，请在此基础上进行差异对比（Delta Analysis）：",
                delta_ctx,
                "---",
            ]
        user_prompt_parts += [
            f"请对以下 {len(_DIMENSIONS)} 个维度逐一进行研判：",
            dimensions_desc,
            "",
            _OUTPUT_SCHEMA,
            "",
            "严格要求（违反则输出无效）：",
            "1. situation_summary：必须 350-500 字中文叙述，每条关键判断后内嵌【来源：[发言人/媒体]，[日期]】，结尾含 2-3 条政策建议。",
            "2. key_actor_positions：覆盖美/伊/以/俄/中/UN 六方，每方一行，格式'[行为体]：[立场]（来源+日期）'。",
            "3. conflict_outlook：必须给出乐观/基准/悲观三种情景，每种附触发条件，不得笼统描述。",
            "4. 每个 dimension 的 reasoning：必须明确引用至少 1 条具体信号（写出发言人名称+时间），禁止以无据推断作主要依据。",
            "5. 若某维度确实信息不足，直接写【当前信号不足以判断该维度趋势，trend 维持 stable】，不得空泛猜测。",
        ]

        user_prompt = "\n".join(user_prompt_parts)

        prompt_chars = len(_SYSTEM_PROMPT) + len(user_prompt)
        prompt_est_tokens = prompt_chars // 3
        self.logger.info(
            "开始 LLM 局势研判 | 信号数=%d | 有历史基准=%s | Prompt≈%d字符(≈%d tokens)",
            len(signals), bool(prev), prompt_chars, prompt_est_tokens
        )
        self.logger.info(
            "研判维度列表: %s",
            " | ".join(name for name, _ in _DIMENSIONS)
        )
        import time
        t0 = time.time()
        try:
            from langchain_core.messages import HumanMessage, SystemMessage
            response = self._llm.invoke(
                [
                    SystemMessage(content=_SYSTEM_PROMPT),
                    HumanMessage(content=user_prompt),
                ]
            )
            raw_text = response.content if hasattr(response, "content") else str(response)
        except Exception as exc:
            self.logger.error("LLM 研判调用失败: %s", exc)
            return SituationAssessment(
                assessment_id=assessment_id,
                timestamp=timestamp,
                prev_snapshot_id=prev.assessment_id if prev else "",
                delta_summary=f"LLM 调用失败: {exc}",
                situation_summary=f"LLM 调用失败，无法生成研判摘要：{exc}",
            )

        elapsed = time.time() - t0
        self.logger.info(
            "LLM 研判完成 | 耗时=%.1fs | 输出=%d字符",
            elapsed, len(raw_text)
        )

        result = _parse_assessment(raw_text, signals, prev, assessment_id, timestamp)
        self.logger.info(
            "研判解析结果 | overall_trend=%s | 维度数=%d | delta=%s",
            result.overall_trend, len(result.dimensions),
            result.delta_summary[:60] if result.delta_summary else "(无)"
        )
        for dim in result.dimensions:
            self.logger.info(
                "  维度[%s]: trend=%s confidence=%s | %s",
                dim.dimension_name, dim.trend, dim.confidence,
                dim.reasoning[:60]
            )
        return result


__all__ = ["SituationAssessor"]
