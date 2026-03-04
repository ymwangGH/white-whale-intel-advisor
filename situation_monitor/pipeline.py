"""
situation_monitor 主流程编排。

全流程（run）：
  Step 0: 多源信号采集（MCP / Grok X / Grok Web / Truth Social / 硬指标）
  Step 1: 历史快照加载与 Delta 准备
  Step 2: LLM 地缘政治局势研判
  Step 3: 快照持久化
  Step 4: 生成局势内参报告

两段式（网络环境切换场景）：
  run_collect  —— 仅执行 Step 0，将信号保存到 output/signals/，需要"对外网络"
  run_assess   —— 加载信号文件，执行 Step 1-4，需要"DashScope 网络"
"""

import json
import logging
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

from situation_monitor.assessor import SituationAssessor
from situation_monitor.collector import SituationCollector
from situation_monitor.config import SituationConfig
from situation_monitor.models import SituationAssessment, SituationDimension, SituationSignal
from situation_monitor.reporting import save_reports


def _build_logger(cfg: SituationConfig) -> Tuple[logging.Logger, Path]:
    cfg.ensure_dirs()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    log_path = cfg.LOG_DIR / f"situation_watch_{ts}.log"

    logger = logging.getLogger(f"situation_monitor.{ts}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger, log_path


def _load_latest_snapshot(cfg: SituationConfig, logger: logging.Logger) -> Optional[SituationAssessment]:
    snapshot_dir = cfg.SNAPSHOT_DIR
    if not snapshot_dir.exists():
        return None
    snapshots = sorted(snapshot_dir.glob("snapshot_*.jsonl"), reverse=True)
    if not snapshots:
        logger.info("无历史快照，冷启动模式")
        return None
    latest = snapshots[0]
    try:
        with open(latest, "r", encoding="utf-8") as f:
            data = json.loads(f.read().strip())
        dims = [
            SituationDimension(
                dimension_name=str(d.get("dimension_name", "")),
                trend=str(d.get("trend", "stable")),
                confidence=str(d.get("confidence", "低")),
                reasoning=str(d.get("reasoning", "")),
                evidence_signal_ids=list(d.get("evidence_signal_ids", [])),
            )
            for d in (data.get("dimensions") or [])
        ]
        assessment = SituationAssessment(
            assessment_id=str(data.get("assessment_id", "")),
            timestamp=str(data.get("timestamp", "")),
            prev_snapshot_id=str(data.get("prev_snapshot_id", "")),
            delta_summary=str(data.get("delta_summary", "")),
            dimensions=dims,
            overall_trend=str(data.get("overall_trend", "stable")),
            situation_summary=str(data.get("situation_summary", "")),
            conflict_outlook=str(data.get("conflict_outlook", "")),
            key_actor_positions=str(data.get("key_actor_positions", "")),
        )
        logger.info("已加载历史快照: %s（时间戳：%s）", latest.name, assessment.timestamp)
        return assessment
    except Exception as exc:
        logger.warning("加载历史快照失败 %s: %s", latest.name, exc)
        return None


def _save_snapshot(
    cfg: SituationConfig,
    assessment: SituationAssessment,
    logger: logging.Logger,
) -> Path:
    cfg.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    path = cfg.SNAPSHOT_DIR / f"snapshot_{ts}.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(asdict(assessment), ensure_ascii=False))
    logger.info("快照已保存: %s", path.name)
    return path


def run(
    cfg: Optional[SituationConfig] = None,
    topic_ids: Optional[List[str]] = None,
    lookback_hours: int = 24,
    use_grok: bool = True,
    cold_start: bool = False,
) -> SituationAssessment:
    if cfg is None:
        cfg = SituationConfig()
    cfg.ensure_dirs()
    logger, log_path = _build_logger(cfg)

    logger.info(
        "=== situation-watch 启动 | topics=%s | hours=%s | grok=%s | cold_start=%s ===",
        topic_ids or "全部",
        lookback_hours,
        use_grok,
        cold_start,
    )

    import time
    t_total = time.time()

    # Step 0: 多源信号采集
    logger.info("=" * 60)
    logger.info("Step 0 ▶ 多源信号采集")
    logger.info("=" * 60)
    collector = SituationCollector(cfg, logger)
    t0 = time.time()
    try:
        signals: List[SituationSignal] = collector.collect(
            topic_ids=topic_ids,
            lookback_hours=lookback_hours,
            use_grok=use_grok,
        )
    except Exception:
        logger.error("信号采集异常:\n%s", traceback.format_exc())
        signals = []
    logger.info(
        "Step 0 完成 ✓ | 耗时=%.1fs | 有效信号=%d",
        time.time() - t0, len(signals)
    )

    # Step 1: 历史快照加载
    logger.info("=" * 60)
    logger.info("Step 1 ▶ 加载历史快照（Delta Analysis）")
    logger.info("=" * 60)
    prev_assessment: Optional[SituationAssessment] = None
    if not cold_start:
        prev_assessment = _load_latest_snapshot(cfg, logger)
    else:
        logger.info("cold_start=True，跳过历史快照加载")
    logger.info(
        "Step 1 完成 ✓ | 历史基准=%s",
        f"有（ID={prev_assessment.assessment_id}，时间={prev_assessment.timestamp}）"
        if prev_assessment else "无（冷启动）"
    )

    # Step 2: LLM 局势研判
    logger.info("=" * 60)
    logger.info("Step 2 ▶ LLM 局势研判")
    logger.info("=" * 60)
    if not signals:
        logger.warning("信号数量为 0，研判结论可信度极低，建议检查数据源配置")
    assessor = SituationAssessor(cfg, logger)
    t0 = time.time()
    try:
        assessment = assessor.assess(signals, prev=prev_assessment)
    except Exception:
        logger.error("研判异常:\n%s", traceback.format_exc())
        import hashlib
        ts_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        assessment = SituationAssessment(
            assessment_id=hashlib.md5(ts_now.encode()).hexdigest()[:12],
            timestamp=ts_now,
            prev_snapshot_id=prev_assessment.assessment_id if prev_assessment else "",
            delta_summary="研判流程异常，请查看日志",
        )
    logger.info(
        "Step 2 完成 ✓ | 耗时=%.1fs | overall_trend=%s | 维度数=%d",
        time.time() - t0, assessment.overall_trend, len(assessment.dimensions)
    )

    # Step 3: 快照持久化
    logger.info("=" * 60)
    logger.info("Step 3 ▶ 保存快照")
    logger.info("=" * 60)
    t0 = time.time()
    try:
        snap_path = _save_snapshot(cfg, assessment, logger)
        logger.info("Step 3 完成 ✓ | 耗时=%.1fs | 文件=%s", time.time() - t0, snap_path.name)
    except Exception:
        logger.error("快照保存异常:\n%s", traceback.format_exc())

    # Step 4: 生成局势内参报告
    logger.info("=" * 60)
    logger.info("Step 4 ▶ 生成局势内参报告")
    logger.info("=" * 60)
    t0 = time.time()
    try:
        brief_path = save_reports(cfg, assessment, signals, logger)
        logger.info(
            "Step 4 完成 ✓ | 耗时=%.1fs | 局势内参=%s",
            time.time() - t0, brief_path.name,
        )
    except Exception:
        logger.error("报告生成异常:\n%s", traceback.format_exc())
        brief_path = Path("(生成失败)")

    logger.info("=" * 60)
    logger.info(
        "situation-watch 全流程完成 | 总耗时=%.1fs | 日志: %s",
        time.time() - t_total, log_path.name
    )
    logger.info("=" * 60)

    print("\n=== 中东局势研判完成 ===")
    print(f"- 整体态势：{assessment.overall_trend}")
    print(f"- 研判维度：{len(assessment.dimensions)} 个")
    print(f"- 信号总数：{len(signals)}")
    print(f"- 局势内参：{brief_path}")
    print(f"- 运行日志：{log_path}")

    return assessment


def _signals_path(cfg: SituationConfig) -> Path:
    """默认信号中间文件路径（最新一份）。"""
    return cfg.SIGNALS_DIR / "signals_latest.jsonl"


def _save_signals(
    cfg: SituationConfig,
    signals: List[SituationSignal],
    logger: logging.Logger,
) -> Path:
    """将采集到的信号序列化为 JSONL 文件，供 run_assess 读取。"""
    cfg.SIGNALS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    ts_path = cfg.SIGNALS_DIR / f"signals_{ts}.jsonl"
    latest_path = _signals_path(cfg)

    payload = {
        "collected_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(signals),
        "signals": [asdict(s) for s in signals],
    }
    data = json.dumps(payload, ensure_ascii=False)
    ts_path.write_text(data, encoding="utf-8")
    latest_path.write_text(data, encoding="utf-8")
    logger.info("信号已保存: %s（%d 条）", ts_path.name, len(signals))
    logger.info("同步更新 latest: %s", latest_path.name)
    return ts_path


def _load_signals(
    signals_file: Optional[Path],
    cfg: SituationConfig,
    logger: logging.Logger,
) -> List[SituationSignal]:
    """从 JSONL 文件反序列化信号列表。"""
    path = signals_file or _signals_path(cfg)
    if not path.exists():
        raise FileNotFoundError(
            f"信号文件不存在: {path}\n"
            "请先在对外网络环境中运行: python -m situation_monitor --collect-only"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        collected_at = data.get("collected_at", "未知")
        raw_signals = data.get("signals", [])
    except Exception as exc:
        raise ValueError(f"信号文件解析失败 {path}: {exc}") from exc

    signals = []
    for item in raw_signals:
        signals.append(
            SituationSignal(
                signal_id=str(item.get("signal_id", "")),
                title=str(item.get("title", "")),
                url=str(item.get("url", "")),
                content=str(item.get("content", "")),
                published_at=str(item.get("published_at", "")),
                source_tier=str(item.get("source_tier", "T3")),
                signal_type=str(item.get("signal_type", "official_statement")),
                trust_level=str(item.get("trust_level", "unconfirmed")),
                source_name=str(item.get("source_name", "")),
                impact_area=str(item.get("impact_area", "")),
                intensity_score=int(item.get("intensity_score", 0)),
                actor_name=str(item.get("actor_name", "")),
                actor_country=str(item.get("actor_country", "")),
                platform=str(item.get("platform", "")),
            )
        )
    logger.info(
        "已加载信号文件: %s | 采集时间=%s | 信号数=%d",
        path.name, collected_at, len(signals),
    )
    return signals


def run_collect(
    cfg: Optional[SituationConfig] = None,
    topic_ids: Optional[List[str]] = None,
    lookback_hours: int = 24,
    use_grok: bool = True,
) -> Path:
    """
    仅执行信号采集（Step 0），将结果保存到 output/signals/。

    在"对外网络"环境中运行（需要访问 Grok / Yahoo Finance / Truth Social）。
    无需 DashScope，不调用任何 LLM。

    返回：信号文件路径
    """
    if cfg is None:
        cfg = SituationConfig()
    cfg.ensure_dirs()
    logger, log_path = _build_logger(cfg)

    logger.info(
        "=== situation-watch [采集阶段] 启动 | topics=%s | hours=%s | grok=%s ===",
        topic_ids or "全部", lookback_hours, use_grok,
    )

    import time
    t_total = time.time()

    collector = SituationCollector(cfg, logger)
    t0 = time.time()
    try:
        signals: List[SituationSignal] = collector.collect(
            topic_ids=topic_ids,
            lookback_hours=lookback_hours,
            use_grok=use_grok,
        )
    except Exception:
        logger.error("信号采集异常:\n%s", traceback.format_exc())
        signals = []
    logger.info("采集完成 ✓ | 耗时=%.1fs | 有效信号=%d", time.time() - t0, len(signals))

    signals_path = _save_signals(cfg, signals, logger)

    logger.info(
        "=== [采集阶段] 完成 | 总耗时=%.1fs | 日志: %s ===",
        time.time() - t_total, log_path.name,
    )

    print("\n=== 信号采集完成（请切换到 DashScope 网络后执行研判）===")
    print(f"- 信号总数：{len(signals)}")
    print(f"- 信号文件：{signals_path}")
    print(f"- 运行日志：{log_path}")
    print(f"\n下一步命令：python -m situation_monitor --assess-only")

    return signals_path


def run_assess(
    cfg: Optional[SituationConfig] = None,
    signals_file: Optional[Path] = None,
    cold_start: bool = False,
) -> SituationAssessment:
    """
    加载已采集的信号，执行 LLM 研判 + 生成报告（Step 1-4）。

    在"DashScope 网络"环境中运行，不依赖任何对外采集接口。

    Args:
        signals_file: 信号 JSONL 文件路径，默认读 output/signals/signals_latest.jsonl
        cold_start:   是否忽略历史快照
    返回：SituationAssessment
    """
    if cfg is None:
        cfg = SituationConfig()
    cfg.ensure_dirs()
    logger, log_path = _build_logger(cfg)

    logger.info(
        "=== situation-watch [研判阶段] 启动 | signals_file=%s | cold_start=%s ===",
        signals_file or "latest", cold_start,
    )

    import time
    t_total = time.time()

    # 加载信号
    logger.info("=" * 60)
    logger.info("Step 0' ▶ 加载信号文件")
    logger.info("=" * 60)
    try:
        signals = _load_signals(signals_file, cfg, logger)
    except (FileNotFoundError, ValueError) as exc:
        logger.error("%s", exc)
        print(f"\n[错误] {exc}")
        raise

    # Step 1: 历史快照加载
    logger.info("=" * 60)
    logger.info("Step 1 ▶ 加载历史快照（Delta Analysis）")
    logger.info("=" * 60)
    prev_assessment: Optional[SituationAssessment] = None
    if not cold_start:
        prev_assessment = _load_latest_snapshot(cfg, logger)
    else:
        logger.info("cold_start=True，跳过历史快照加载")

    # Step 2: LLM 研判
    logger.info("=" * 60)
    logger.info("Step 2 ▶ LLM 局势研判")
    logger.info("=" * 60)
    if not signals:
        logger.warning("信号数量为 0，研判结论可信度极低")
    assessor = SituationAssessor(cfg, logger)
    t0 = time.time()
    try:
        assessment = assessor.assess(signals, prev=prev_assessment)
    except Exception:
        logger.error("研判异常:\n%s", traceback.format_exc())
        import hashlib
        ts_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        assessment = SituationAssessment(
            assessment_id=hashlib.md5(ts_now.encode()).hexdigest()[:12],
            timestamp=ts_now,
            prev_snapshot_id=prev_assessment.assessment_id if prev_assessment else "",
            delta_summary="研判流程异常，请查看日志",
        )
    logger.info(
        "Step 2 完成 ✓ | 耗时=%.1fs | overall_trend=%s | 维度数=%d",
        time.time() - t0, assessment.overall_trend, len(assessment.dimensions),
    )

    # Step 3: 快照持久化
    logger.info("=" * 60)
    logger.info("Step 3 ▶ 保存快照")
    logger.info("=" * 60)
    try:
        snap_path = _save_snapshot(cfg, assessment, logger)
        logger.info("Step 3 完成 ✓ | 文件=%s", snap_path.name)
    except Exception:
        logger.error("快照保存异常:\n%s", traceback.format_exc())

    # Step 4: 生成报告
    logger.info("=" * 60)
    logger.info("Step 4 ▶ 生成局势内参报告")
    logger.info("=" * 60)
    try:
        brief_path = save_reports(cfg, assessment, signals, logger)
        logger.info("Step 4 完成 ✓ | 局势内参=%s", brief_path.name)
    except Exception:
        logger.error("报告生成异常:\n%s", traceback.format_exc())
        brief_path = Path("(生成失败)")

    logger.info(
        "=== [研判阶段] 完成 | 总耗时=%.1fs | 日志: %s ===",
        time.time() - t_total, log_path.name,
    )

    print("\n=== 中东局势研判完成 ===")
    print(f"- 整体态势：{assessment.overall_trend}")
    print(f"- 研判维度：{len(assessment.dimensions)} 个")
    print(f"- 信号总数：{len(signals)}")
    print(f"- 局势内参：{brief_path}")
    print(f"- 运行日志：{log_path}")

    return assessment


__all__ = ["run", "run_collect", "run_assess"]
