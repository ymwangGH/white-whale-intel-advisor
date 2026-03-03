import logging
from datetime import datetime
from pathlib import Path

from intel_advisor.config import AppConfig


def build_run_logger(cfg: AppConfig, task_name: str) -> tuple[logging.Logger, Path]:
    cfg.LOG_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = cfg.LOG_DIR / f"{task_name}_{ts}.log"

    logger = logging.getLogger(f"intel_advisor.{task_name}.{ts}")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)

    logger.handlers.clear()
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger, log_path


__all__ = ["build_run_logger"]
