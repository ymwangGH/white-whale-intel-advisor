"""
situation_monitor — 局势监测与研判包。
用法：
    python -m situation_monitor
    python -m situation_monitor --topics "uae_airspace,iran_conflict_intensity" --hours 12
"""

from situation_monitor.config import SituationConfig
from situation_monitor.models import SituationAssessment, SituationDimension, SituationSignal
from situation_monitor.pipeline import run

__all__ = [
    "SituationConfig",
    "SituationSignal",
    "SituationDimension",
    "SituationAssessment",
    "run",
]
