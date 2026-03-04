from dataclasses import dataclass, field
from typing import List


@dataclass
class SituationSignal:
    signal_id: str
    title: str
    url: str
    content: str
    published_at: str
    source_tier: str
    signal_type: str
    trust_level: str
    source_name: str
    impact_area: str = ""
    intensity_score: int = 0
    # 地缘政治情报扩展字段
    actor_name: str = ""      # 发言人，如 "Donald Trump"、"Ali Khamenei"
    actor_country: str = ""   # 所属国家/组织，如 "US"、"Iran"、"UN"
    platform: str = ""        # 发布平台："Truth Social"/"X"/"press_release"/"news"


@dataclass
class SituationDimension:
    dimension_name: str
    trend: str
    confidence: str
    reasoning: str
    evidence_signal_ids: List[str] = field(default_factory=list)


@dataclass
class SituationAssessment:
    assessment_id: str
    timestamp: str
    prev_snapshot_id: str
    delta_summary: str
    dimensions: List[SituationDimension] = field(default_factory=list)
    overall_trend: str = "stable"
    situation_summary: str = ""
    # 地缘政治情报字段（替换旧版旅客相关字段）
    conflict_outlook: str = ""       # 冲突走向前景：乐观/基准/悲观三情景描述
    key_actor_positions: str = ""    # 各方核心立场一句话汇总（表格格式）


SIGNAL_TYPES = (
    "ceasefire_signal",
    "escalation_signal",
    "leader_statement",        # 国家元首/政府首脑直接表态
    "diplomatic_statement",    # 外交部长、特使、官方外交渠道表态
    "military_report",         # 军事行动报告、战场态势
    "official_statement",      # 官方机构声明（不含外交/军事）
    "hard_indicator",          # 硬指标（原油价格、货币汇率）
)

TREND_VALUES = ("escalating", "stable", "de-escalating")
CONFIDENCE_VALUES = ("高", "中", "低")
TRUST_LEVELS = ("confirmed", "unconfirmed", "rumor")
SOURCE_TIERS = ("T1", "T2", "T3", "X-verified", "X-unverified", "TruthSocial-T1")

__all__ = [
    "SituationSignal",
    "SituationDimension",
    "SituationAssessment",
    "SIGNAL_TYPES",
    "TREND_VALUES",
    "CONFIDENCE_VALUES",
    "TRUST_LEVELS",
    "SOURCE_TIERS",
]
