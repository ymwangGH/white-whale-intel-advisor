from datetime import datetime
from pathlib import Path
from typing import List, Tuple

from intel_advisor.advisory_editor import build_editor_pool, select_balanced_questions
from intel_advisor.config import AppConfig
from intel_advisor.models import JudgedClaim


def _pick_key_points(pool_items: List[dict], top_n: int = 4) -> List[dict]:
    return pool_items[:top_n]


def render_qa_markdown(judged_claims: List[JudgedClaim], report_date: str) -> str:
    pool = build_editor_pool(judged_claims)
    selected = select_balanced_questions(pool, max_n=10)
    lines: List[str] = []
    lines.append(f"# 📢 {report_date} 小白鲸志愿者总结：UAE 最新情况 Q&A")
    lines.append("")
    lines.append("🔥 = = = 今日先看这 4 点 = = =")
    for idx, item in enumerate(_pick_key_points(selected, top_n=4), start=1):
        lines.append(f"{idx}. {item['topic']}：{item['claim_text']}（信度：{item['confidence']}）")
    lines.append("")
    lines.append("## 问答详情（按 3.2 模板）")

    for i, item in enumerate(selected, start=1):
        lines.append("")
        lines.append(f"### 问题{i}：{item['question']}")
        lines.append(
            f"- 志愿者判断：{item['claim_text']}（结论：{item['judgement']}；信度级别：{item['confidence']}）"
        )
        if item["official_evidence"]:
            lines.append("- 官方消息：")
            for e in item["official_evidence"]:
                lines.append(
                    f"  - [{e.publisher}] {e.title}（{e.published_at}）{e.quote} {e.url}".rstrip()
                )
        else:
            lines.append("- 官方消息：暂无直连官方证据，已标记待核实。")
        if item["community_evidence"]:
            lines.append("- 群友交叉验证：")
            for c in item["community_evidence"][:2]:
                lines.append(f'  - "{c}"')
        else:
            lines.append("- 群友交叉验证：暂无可引用原文。")
        if item["conflict_notes"]:
            lines.append("- 冲突信息：")
            for c in item["conflict_notes"][:2]:
                lines.append(f"  - 反向信息：{c}")
        lines.append(f"- 行动建议：{item['action_advice']}")
    return "\n".join(lines) + "\n"


def render_brief_markdown(judged_claims: List[JudgedClaim], report_date: str) -> str:
    pool = build_editor_pool(judged_claims)
    selected = select_balanced_questions(pool, max_n=8)
    key_points = _pick_key_points(selected, top_n=6)
    lines: List[str] = []
    lines.append(f"# {report_date} 资讯简报（3.2模板）")
    lines.append("")
    lines.append("## 核心结论")
    for i, item in enumerate(key_points, start=1):
        lines.append(
            f"{i}. [{item['topic']}] {item['claim_text']}（信度：{item['confidence']}，结论：{item['judgement']}）"
        )
    lines.append("")
    lines.append("## 待核实事项")
    uncertain = [x for x in selected if x["confidence"] == "低" or x["judgement"] == "待核实"]
    if not uncertain:
        lines.append("- 暂无。")
    else:
        for item in uncertain[:8]:
            lines.append(f"- [{item['topic']}] {item['claim_text']}")
    return "\n".join(lines) + "\n"


def save_advisory_reports(cfg: AppConfig, judged_claims: List[JudgedClaim]) -> Tuple[Path, Path]:
    cfg.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    date_tag = now.strftime("%m.%d %H:%M")
    day_tag = now.strftime("%Y-%m-%d")
    qa_path = cfg.REPORT_DIR / f"qa_{day_tag}.md"
    brief_path = cfg.REPORT_DIR / f"daily_brief_{day_tag}.md"
    qa_path.write_text(render_qa_markdown(judged_claims, date_tag), encoding="utf-8")
    brief_path.write_text(render_brief_markdown(judged_claims, date_tag), encoding="utf-8")
    return qa_path, brief_path
