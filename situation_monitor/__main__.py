"""
独立 CLI 入口。

运行方式：
  全流程（单一网络环境）：
    python -m situation_monitor

  两段式（网络环境切换）：
    # 阶段一：在可访问 Grok/Yahoo/Truth Social 的网络中
    python -m situation_monitor --collect-only

    # 切换网络后，阶段二：在可访问 DashScope 的网络中
    python -m situation_monitor --assess-only
"""

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from situation_monitor.config import SituationConfig
from situation_monitor.pipeline import run, run_assess, run_collect


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m situation_monitor",
        description="中东局势监测与研判 Pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
两段式运行（用于采集网络与 LLM 网络不同的场景）：
  Step1  python -m situation_monitor --collect-only   # 采集信号，保存到本地
  Step2  python -m situation_monitor --assess-only    # 加载信号，调用 LLM 出报告
        """,
    )

    # ── 运行模式 ──
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--collect-only",
        action="store_true",
        default=False,
        help="仅采集信号并保存，不调用 LLM（在对外网络环境中运行）",
    )
    mode_group.add_argument(
        "--assess-only",
        action="store_true",
        default=False,
        help="从已保存的信号文件加载，仅执行 LLM 研判+报告（在 DashScope 网络中运行）",
    )

    # ── 采集参数（全流程 / --collect-only 有效）──
    parser.add_argument(
        "--topics",
        type=str,
        default="",
        help=(
            "逗号分隔的主题 ID，留空则运行全部。"
            "可用 ID: trump_middle_east, iran_leadership, "
            "israel_military_diplomatic, us_iran_nuclear_diplomacy, "
            "great_power_russia_china, un_ceasefire_multilateral"
        ),
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help="信号采集回溯时间窗口（小时），默认 24",
    )
    parser.add_argument(
        "--no-grok",
        action="store_true",
        default=False,
        help="禁用 Grok / X 搜索（无 API Key 或调试时使用）",
    )

    # ── 研判参数（全流程 / --assess-only 有效）──
    parser.add_argument(
        "--signals-file",
        type=str,
        default="",
        help=(
            "--assess-only 模式下使用：指定信号 JSONL 文件路径。"
            "默认读取 output/signals/signals_latest.jsonl"
        ),
    )
    parser.add_argument(
        "--cold-start",
        action="store_true",
        default=False,
        help="强制忽略历史快照，以全量分析模式运行",
    )

    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    cfg = SituationConfig()

    topic_ids: Optional[List[str]] = None
    if args.topics.strip():
        topic_ids = [t.strip() for t in args.topics.split(",") if t.strip()]

    use_grok = not args.no_grok
    if use_grok and not cfg.grok_enabled:
        print(
            "[警告] 未配置 GROK_API_KEY，自动禁用 Grok 搜索。"
            "如需启用，请设置环境变量：$env:GROK_API_KEY='xai-xxx'"
        )
        use_grok = False

    # ── 仅采集 ──
    if args.collect_only:
        run_collect(
            cfg=cfg,
            topic_ids=topic_ids,
            lookback_hours=args.hours,
            use_grok=use_grok,
        )
        return

    # ── 仅研判 ──
    if args.assess_only:
        if not cfg.DASHSCOPE_API_KEY:
            print("[错误] 未配置 DASHSCOPE_API_KEY，LLM 研判模块无法运行，程序退出。")
            sys.exit(1)
        signals_file: Optional[Path] = (
            Path(args.signals_file) if args.signals_file.strip() else None
        )
        run_assess(
            cfg=cfg,
            signals_file=signals_file,
            cold_start=args.cold_start,
        )
        return

    # ── 全流程（默认）──
    if not cfg.DASHSCOPE_API_KEY:
        print("[错误] 未配置 DASHSCOPE_API_KEY，LLM 研判模块无法运行，程序退出。")
        sys.exit(1)

    run(
        cfg=cfg,
        topic_ids=topic_ids,
        lookback_hours=args.hours,
        use_grok=use_grok,
        cold_start=args.cold_start,
    )


if __name__ == "__main__":
    main()
