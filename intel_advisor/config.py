from dataclasses import dataclass
import os
from pathlib import Path


@dataclass
class AppConfig:
    """运行配置。intel_advisor 独立资源目录与路径管理。"""

    PACKAGE_DIR: Path = Path(__file__).resolve().parent
    PROJECT_ROOT: Path = PACKAGE_DIR.parent
    RESOURCES_DIR: Path = Path(
        os.getenv("ADVISORY_RESOURCES_DIR", str(PACKAGE_DIR / "resources"))
    )
    DATA_DIR: Path = RESOURCES_DIR / "data"
    RAW_DATA_DIR: Path = DATA_DIR / "raw"
    PROCESSED_DATA_DIR: Path = DATA_DIR / "processed"
    OUTPUT_DIR: Path = RESOURCES_DIR / "output"
    SUMMARY_DIR: Path = OUTPUT_DIR / "summary"
    REPORT_DIR: Path = OUTPUT_DIR / "reports"
    EVIDENCE_DIR: Path = OUTPUT_DIR / "evidence"
    CHROMA_DIR: Path = OUTPUT_DIR / "chroma"
    LOG_DIR: Path = OUTPUT_DIR / "logs"
    OFFICIAL_SOURCE_CONFIG: Path = RESOURCES_DIR / "official_sources.json"

    DASHSCOPE_API_KEY: str = os.getenv("DASHSCOPE_API_KEY", "").strip()
    CSV_PATH: str = os.getenv("ADVISORY_CSV_PATH", str(PROCESSED_DATA_DIR / "records_2026-03-02.csv"))
    CHROMA_PERSIST_DIR: str = os.getenv("CHROMA_PERSIST_DIR", str(CHROMA_DIR))
    CHROMA_COLLECTION_NAME: str = os.getenv("CHROMA_COLLECTION_NAME", "advisory_clean_records")
    CHAT_MODEL_NAME: str = "qwen3-max"
    EMBEDDING_MODEL_NAME: str = "text-embedding-v4"
    COMPATIBLE_BASE_URL: str = os.getenv(
        "DASHSCOPE_COMPAT_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    REQUEST_TIMEOUT: int = int(os.getenv("DASHSCOPE_REQUEST_TIMEOUT", "60"))
    TEMPERATURE: float = 0.1
    TOP_K: int = 6

    def ensure_resource_dirs(self) -> None:
        for p in (
            self.RESOURCES_DIR,
            self.DATA_DIR,
            self.RAW_DATA_DIR,
            self.PROCESSED_DATA_DIR,
            self.OUTPUT_DIR,
            self.SUMMARY_DIR,
            self.REPORT_DIR,
            self.EVIDENCE_DIR,
            self.LOG_DIR,
        ):
            p.mkdir(parents=True, exist_ok=True)
        Path(self.CHROMA_PERSIST_DIR).mkdir(parents=True, exist_ok=True)

    def resolve_user_path(self, path_str: str) -> Path:
        p = Path(path_str).expanduser()
        if p.is_absolute():
            return p
        return (self.PROJECT_ROOT / p).resolve()

    def display_path(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.PROJECT_ROOT.resolve()))
        except Exception:
            return str(path)

    def resolved_csv_path(self) -> Path:
        return self.resolve_user_path(self.CSV_PATH)

    def summary_output_path_for(self, csv_path: Path) -> Path:
        csv_stem = csv_path.stem
        return self.SUMMARY_DIR / f"summary_{csv_stem}.md"

    def validate(self, need_csv: bool = True) -> None:
        self.ensure_resource_dirs()
        if need_csv and (not self.resolved_csv_path().exists()):
            raise FileNotFoundError(f"CSV 文件不存在: {self.resolved_csv_path()}")
        if not self.DASHSCOPE_API_KEY:
            raise ValueError("未设置 DASHSCOPE_API_KEY，请先配置环境变量。")


__all__ = ["AppConfig"]
