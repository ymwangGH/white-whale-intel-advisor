import os
from dataclasses import dataclass
from pathlib import Path

_PKG_DIR = Path(__file__).resolve().parent


@dataclass
class SituationConfig:
    OUTPUT_DIR: Path = _PKG_DIR / "output"
    SNAPSHOT_DIR: Path = _PKG_DIR / "output" / "snapshots"
    REPORT_DIR: Path = _PKG_DIR / "output" / "reports"
    LOG_DIR: Path = _PKG_DIR / "output" / "logs"
    SIGNALS_DIR: Path = _PKG_DIR / "output" / "signals"   # 两段式信号中间文件
    RESOURCES_DIR: Path = _PKG_DIR / "resources"
    OFFICIAL_SOURCE_CONFIG: Path = (
        _PKG_DIR.parent / "intel_advisor" / "resources" / "official_sources.json"
    )

    # xAI / Grok
    GROK_API_KEY: str = os.getenv("GROK_API_KEY", "")
    GROK_MODEL: str = os.getenv("GROK_MODEL", "grok-3")
    GROK_SEARCH_MODEL: str = os.getenv("GROK_SEARCH_MODEL", "grok-3")

    # Hard indicators
    FOREX_API_KEY: str = os.getenv("FOREX_API_KEY", "")
    AVIATION_STACK_KEY: str = os.getenv("AVIATION_STACK_KEY", "")

    # LLM for assessment (reuse DashScope, 与 intel_advisor 共享同一 Key)
    DASHSCOPE_API_KEY: str = os.getenv("DASHSCOPE_API_KEY", "")
    CHAT_MODEL_NAME: str = os.getenv("SITUATION_CHAT_MODEL", "qwen3-max")
    COMPATIBLE_BASE_URL: str = os.getenv(
        "DASHSCOPE_COMPAT_BASE_URL",
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
    )
    TEMPERATURE: float = 0.1
    REQUEST_TIMEOUT: int = int(os.getenv("DASHSCOPE_REQUEST_TIMEOUT", "120"))

    # MCP (reuse from intel_advisor env)
    MCP_SEARCH_COMMAND: str = os.getenv("MCP_SEARCH_COMMAND", "")

    def ensure_dirs(self) -> None:
        for p in (
            self.OUTPUT_DIR, self.SNAPSHOT_DIR, self.REPORT_DIR,
            self.LOG_DIR, self.SIGNALS_DIR,
        ):
            p.mkdir(parents=True, exist_ok=True)

    @property
    def grok_enabled(self) -> bool:
        return bool(self.GROK_API_KEY)

    @property
    def aviation_enabled(self) -> bool:
        return bool(self.AVIATION_STACK_KEY)


__all__ = ["SituationConfig"]
