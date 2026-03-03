import argparse
from pathlib import Path
from typing import List

from intel_advisor.advisory_pipeline import (
    extract_claims_step,
    judge_claims_step,
    report_step,
)
from intel_advisor.config import AppConfig
from intel_advisor.connectivity import (
    test_compatible_http,
    test_langchain_llm,
    test_mcp_search,
)
from intel_advisor.logging_utils import build_run_logger


def _default_claims_path(cfg: AppConfig) -> Path:
    return cfg.EVIDENCE_DIR / "advisory_claims_latest.jsonl"


def _default_judged_path(cfg: AppConfig) -> Path:
    return cfg.EVIDENCE_DIR / "advisory_judged_latest.jsonl"


def collect_csv_paths(args: argparse.Namespace, cfg: AppConfig) -> List[Path]:
    csv_dir = getattr(args, "csv_dir", "")
    if csv_dir:
        dir_path = cfg.resolve_user_path(csv_dir)
        if not dir_path.exists() or not dir_path.is_dir():
            raise FileNotFoundError(f"CSV 目录不存在: {dir_path}")
        pattern = getattr(args, "glob", "*.csv")
        files = sorted(dir_path.glob(pattern))
        if not files:
            raise FileNotFoundError(f"目录下未找到匹配文件: {dir_path} / {pattern}")
        return [f.resolve() for f in files if f.is_file()]
    one = cfg.resolve_user_path(getattr(args, "csv", str(cfg.PROCESSED_DATA_DIR / "records_2026-03-02.csv")))
    if not one.exists():
        raise FileNotFoundError(f"CSV 文件不存在: {one}")
    return [one]


def run_advisory_extract(cfg: AppConfig, csv_paths: List[Path], claims_out: Path, max_chunks_per_file: int = 0) -> None:
    logger, log_path = build_run_logger(cfg, "advisory_extract")
    claims_path, claim_count, failed_files = extract_claims_step(
        cfg,
        csv_paths,
        claims_out,
        logger,
        max_chunks_per_file=max_chunks_per_file,
    )
    print("\n=== Advisory Step1 完成 ===")
    print(f"- 原子声明输出: {cfg.display_path(claims_path)}")
    print(f"- 原子声明数: {claim_count}")
    print(f"- 日志: {cfg.display_path(log_path)}")
    if failed_files:
        print("以下文件处理失败（其余文件已完成）：")
        for item in failed_files:
            print(f"- {item}")


def run_advisory_judge(cfg: AppConfig, claims_in: Path, judged_out: Path) -> None:
    logger, log_path = build_run_logger(cfg, "advisory_judge")
    judged_path, judged_count = judge_claims_step(cfg, claims_in, judged_out, logger)
    print("\n=== Advisory Step2 完成 ===")
    print(f"- 裁决结果输出: {cfg.display_path(judged_path)}")
    print(f"- 结论条目数: {judged_count}")
    print(f"- 日志: {cfg.display_path(log_path)}")


def run_advisory_report(cfg: AppConfig, judged_in: Path) -> None:
    logger, log_path = build_run_logger(cfg, "advisory_report")
    qa_path, brief_path, judged_count = report_step(cfg, judged_in, logger)
    print("\n=== Advisory Step3 完成 ===")
    print(f"- Q&A: {cfg.display_path(qa_path)}")
    print(f"- 简报: {cfg.display_path(brief_path)}")
    print(f"- 输入结论条目数: {judged_count}")
    print(f"- 日志: {cfg.display_path(log_path)}")


def run_advisory(cfg: AppConfig, csv_paths: List[Path], claims_out: Path, judged_out: Path, max_chunks_per_file: int = 0) -> None:
    logger, log_path = build_run_logger(cfg, "advisory")
    claims_path, claim_count, failed_files = extract_claims_step(
        cfg,
        csv_paths,
        claims_out,
        logger,
        max_chunks_per_file=max_chunks_per_file,
    )
    judged_path, judged_count = judge_claims_step(cfg, claims_path, judged_out, logger)
    qa_path, brief_path, _ = report_step(cfg, judged_path, logger)
    print("\n=== 咨询报告已生成 ===")
    print(f"- Q&A: {cfg.display_path(qa_path)}")
    print(f"- 简报: {cfg.display_path(brief_path)}")
    print(f"- 原子声明总数(去重后): {claim_count}")
    print(f"- 结论条目数: {judged_count}")
    print(f"- 日志: {cfg.display_path(log_path)}")
    if failed_files:
        print("以下文件处理失败（其余文件已完成）：")
        for item in failed_files:
            print(f"- {item}")


def run_test_conn(cfg: AppConfig) -> None:
    ok_http, msg_http = test_compatible_http(cfg)
    ok_lc, msg_lc = test_langchain_llm(cfg)
    print("=== 连通性测试结果 ===")
    print(f"[HTTP compatible-mode] {'PASS' if ok_http else 'FAIL'} - {msg_http}")
    print(f"[LangChain 调用链] {'PASS' if ok_lc else 'FAIL'} - {msg_lc}")


def run_test_mcp() -> None:
    ok, msg = test_mcp_search()
    print("=== MCP 新闻检索测试结果 ===")
    print(f"[MCP Search] {'PASS' if ok else 'FAIL'} - {msg}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="intel_advisor 咨询生成主流程（新闻先行）")
    parser.add_argument("--csv", type=str, default="", help="单个 CSV 路径")
    parser.add_argument("--csv-dir", type=str, default="", help="CSV 目录路径")
    parser.add_argument("--glob", type=str, default="*.csv", help="与 --csv-dir 配合的文件匹配规则")

    sub = parser.add_subparsers(dest="cmd", required=True)
    advisory_p = sub.add_parser("advisory", help="三步全流程生成 Q&A 与简报")
    advisory_p.add_argument("--claims-out", type=str, default="", help="Step1 原子声明输出 JSONL")
    advisory_p.add_argument("--judged-out", type=str, default="", help="Step2 裁决结果输出 JSONL")
    advisory_p.add_argument("--max-chunks-per-file", type=int, default=0, help="每个 CSV 限制处理前 N 个 chunk")

    extract_p = sub.add_parser("advisory-extract", help="仅执行 Step1：提取原子声明")
    extract_p.add_argument("--claims-out", type=str, default="", help="原子声明输出 JSONL")
    extract_p.add_argument("--max-chunks-per-file", type=int, default=0, help="每个 CSV 限制处理前 N 个 chunk")

    judge_p = sub.add_parser("advisory-judge", help="仅执行 Step2：新闻先行裁决")
    judge_p.add_argument("--claims-in", type=str, default="", help="Step1 输出 JSONL 路径")
    judge_p.add_argument("--judged-out", type=str, default="", help="Step2 裁决输出 JSONL 路径")

    report_p = sub.add_parser("advisory-report", help="仅执行 Step3：生成 Q&A 和简报")
    report_p.add_argument("--judged-in", type=str, default="", help="Step2 输出 JSONL 路径")

    sub.add_parser("test-conn", help="测试模型链路连通性")
    sub.add_parser("test-mcp", help="测试 MCP 新闻检索连通性")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    cfg = AppConfig(CSV_PATH=getattr(args, "csv", str(AppConfig().PROCESSED_DATA_DIR / "records_2026-03-02.csv")))
    has_csv_dir = bool(getattr(args, "csv_dir", ""))
    need_csv = args.cmd in {"advisory", "advisory-extract"}
    cfg.validate(need_csv=(need_csv and not has_csv_dir))

    if args.cmd == "advisory":
        claims_out = cfg.resolve_user_path(args.claims_out) if getattr(args, "claims_out", "") else _default_claims_path(cfg)
        judged_out = cfg.resolve_user_path(args.judged_out) if getattr(args, "judged_out", "") else _default_judged_path(cfg)
        run_advisory(
            cfg,
            collect_csv_paths(args, cfg),
            claims_out,
            judged_out,
            max_chunks_per_file=max(0, int(getattr(args, "max_chunks_per_file", 0))),
        )
    elif args.cmd == "advisory-extract":
        claims_out = cfg.resolve_user_path(args.claims_out) if getattr(args, "claims_out", "") else _default_claims_path(cfg)
        run_advisory_extract(
            cfg,
            collect_csv_paths(args, cfg),
            claims_out,
            max_chunks_per_file=max(0, int(getattr(args, "max_chunks_per_file", 0))),
        )
    elif args.cmd == "advisory-judge":
        claims_in = cfg.resolve_user_path(args.claims_in) if getattr(args, "claims_in", "") else _default_claims_path(cfg)
        judged_out = cfg.resolve_user_path(args.judged_out) if getattr(args, "judged_out", "") else _default_judged_path(cfg)
        run_advisory_judge(cfg, claims_in, judged_out)
    elif args.cmd == "advisory-report":
        judged_in = cfg.resolve_user_path(args.judged_in) if getattr(args, "judged_in", "") else _default_judged_path(cfg)
        run_advisory_report(cfg, judged_in)
    elif args.cmd == "test-conn":
        run_test_conn(cfg)
    elif args.cmd == "test-mcp":
        run_test_mcp()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
