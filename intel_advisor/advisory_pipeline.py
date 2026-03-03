import json
import logging
import traceback
import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Tuple

from intel_advisor.config import AppConfig
from intel_advisor.data_pipeline import (
    aggregate_claims,
    build_judged_claims,
    build_raw_messages,
    chunk_messages_for_claims,
    claims_from_dicts,
    clean_high_value_df,
    load_and_standardize_df,
)
from intel_advisor.extractor import AtomicClaimExtractor
from intel_advisor.models import AtomicClaim, JudgedClaim, OfficialEvidence
from intel_advisor.official_retriever import OfficialEvidenceRetriever
from intel_advisor.reporting import save_advisory_reports

NEWS_FIRST_TOPICS = ("航班", "住宿", "路线", "安全")
NEWS_FIRST_QUESTION_MAP = {
    "航班": "迪拜/阿布扎比现在到底能不能飞？",
    "住宿": "滞留住宿支持现在有吗？迪拜和阿布扎比有何差异？",
    "路线": "目前经阿曼等路线撤离是否可行？风险和成本如何？",
    "安全": "阿布扎比和迪拜本地安全态势如何？",
}
NEWS_FIRST_ACTION_MAP = {
    "航班": "优先以航司官网/App和机场公告为准，不要仅凭群消息前往机场。",
    "住宿": "优先按官方政策与酒店前台核验，并留存航班异常证明与订单记录。",
    "路线": "优先确认边境与中转地实时政策，再决定是否跨境离境。",
    "安全": "减少不必要出行，持续关注官方安全通报与使领馆提醒。",
}


def _write_jsonl(path: Path, records: List[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for item in records:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def _read_jsonl(path: Path) -> List[dict]:
    rows: List[dict] = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def _to_atomic_claim(obj: dict) -> AtomicClaim:
    return AtomicClaim(
        claim_id=str(obj.get("claim_id", "")),
        topic=str(obj.get("topic", "未知")),
        claim_text=str(obj.get("claim_text", "")),
        entity=str(obj.get("entity", "未知")),
        location=str(obj.get("location", "未知")),
        time_scope=str(obj.get("time_scope", "缺失")),
        polarity=str(obj.get("polarity", "uncertain")),
        source_type=str(obj.get("source_type", "unknown")),
        source_file=str(obj.get("source_file", "未知")),
        evidence_from_chat=list(obj.get("evidence_from_chat", []) or []),
        supporting_senders=list(obj.get("supporting_senders", []) or []),
    )


def _to_official_evidence(obj: dict) -> OfficialEvidence:
    return OfficialEvidence(
        source_tier=str(obj.get("source_tier", "T3")),
        publisher=str(obj.get("publisher", "未知来源")),
        title=str(obj.get("title", "")),
        url=str(obj.get("url", "")),
        published_at=str(obj.get("published_at", "未知")),
        quote=str(obj.get("quote", "")),
        matched_reason=str(obj.get("matched_reason", "")),
    )


def _to_judged_claim(obj: dict) -> JudgedClaim:
    official_raw = list(obj.get("official_evidence", []) or [])
    return JudgedClaim(
        claim_id=str(obj.get("claim_id", "")),
        topic=str(obj.get("topic", "未知")),
        question=str(obj.get("question", "")),
        judgement=str(obj.get("judgement", "待核实")),
        confidence=str(obj.get("confidence", "低")),
        claim_text=str(obj.get("claim_text", "")),
        why=str(obj.get("why", "")),
        action_advice=str(obj.get("action_advice", "")),
        official_evidence=[_to_official_evidence(x) for x in official_raw if isinstance(x, dict)],
        community_evidence=list(obj.get("community_evidence", []) or []),
        conflict_notes=list(obj.get("conflict_notes", []) or []),
    )


def _build_news_first_judged(
    claims: List[AtomicClaim],
    topic_seed_map: Dict[str, List[OfficialEvidence]],
) -> List[JudgedClaim]:
    by_topic: Dict[str, List[AtomicClaim]] = {}
    for c in claims:
        by_topic.setdefault(c.topic, []).append(c)

    outputs: List[JudgedClaim] = []
    for topic in NEWS_FIRST_TOPICS:
        official = topic_seed_map.get(topic, [])[:3]
        if not official:
            continue
        topic_claims = by_topic.get(topic, [])
        community_evidence: List[str] = []
        for c in topic_claims:
            for ev in c.evidence_from_chat:
                s = (ev or "").strip()
                if s and s not in community_evidence:
                    community_evidence.append(s)
                if len(community_evidence) >= 3:
                    break
            if len(community_evidence) >= 3:
                break
        headline_parts = [x.title.strip() for x in official if x.title.strip()]
        quote_parts = [x.quote.strip() for x in official if x.quote.strip()]
        claim_text = "；".join(headline_parts[:2]) or "；".join(quote_parts[:2]) or f"{topic}暂无稳定官方结论"
        has_t1 = any(x.source_tier == "T1" for x in official)
        has_t2 = any(x.source_tier == "T2" for x in official)
        if has_t1 and community_evidence:
            judgement, confidence = "成立", "高"
            why = "官方来源已形成主结论，且群聊有同向交叉验证。"
        elif has_t1 or has_t2:
            judgement, confidence = "部分成立", "中"
            why = "已有官方来源支撑，但群聊侧交叉验证仍需继续补充。"
        else:
            judgement, confidence = "待核实", "低"
            why = "已有新闻线索，但缺少高等级官方来源闭环。"
        question = NEWS_FIRST_QUESTION_MAP.get(topic, f"{topic}目前情况如何？")
        outputs.append(
            JudgedClaim(
                claim_id=hashlib.md5(f"news-first|{topic}|{claim_text}".encode("utf-8")).hexdigest(),
                topic=topic,
                question=question,
                judgement=judgement,
                confidence=confidence,
                claim_text=claim_text,
                why=why,
                action_advice=NEWS_FIRST_ACTION_MAP.get(topic, "优先按官方信息行动，群聊信息用于交叉验证。"),
                official_evidence=official,
                community_evidence=community_evidence,
                conflict_notes=[],
            )
        )
    return outputs


def extract_claims_step(
    cfg: AppConfig,
    csv_paths: List[Path],
    output_path: Path,
    logger: logging.Logger,
    max_chunks_per_file: int = 0,
) -> Tuple[Path, int, List[str]]:
    logger.info("STEP1 开始：从 CSV 提取原子声明。文件数=%s", len(csv_paths))
    claim_extractor = AtomicClaimExtractor(cfg)
    all_claims: List[AtomicClaim] = []
    failed_files: List[str] = []
    for csv_path in csv_paths:
        try:
            logger.info("读取 CSV: %s", cfg.display_path(csv_path))
            rows = load_and_standardize_df(str(csv_path))
            cleaned = clean_high_value_df(rows)
            messages = build_raw_messages(cleaned, source_file=csv_path.name)
            chunks = chunk_messages_for_claims(messages, chunk_size=60)
            if max_chunks_per_file > 0:
                chunks = chunks[:max_chunks_per_file]
                logger.info("调试模式：仅处理前 %s 个 chunk", len(chunks))

            def _on_progress(status: str, idx: int, total: int, parsed: int) -> None:
                if status == "start":
                    logger.info("chunk %s/%s 开始", idx, total)
                elif status == "done":
                    logger.info("chunk %s/%s 完成，解析声明=%s", idx, total, parsed)
                elif status == "empty":
                    logger.warning("chunk %s/%s 返回空结果", idx, total)
                elif status == "error":
                    logger.error("chunk %s/%s 调用失败", idx, total)

            claim_dicts = claim_extractor.extract_atomic_claims_from_chunks(
                chunks, progress_callback=_on_progress
            )
            claims = claims_from_dicts(claim_dicts)
            all_claims.extend(claims)
            logger.info(
                "提取完成: %s | 原始=%s 清洗后=%s chunk=%s 原子声明=%s",
                csv_path.name,
                len(rows),
                len(cleaned),
                len(chunks),
                len(claims),
            )
        except Exception as e:
            failed_files.append(f"{csv_path.name}: {type(e).__name__}: {e}")
            logger.error("提取失败: %s\n%s", csv_path.name, traceback.format_exc())
    merged = aggregate_claims(all_claims)
    _write_jsonl(output_path, [asdict(x) for x in merged])
    logger.info("STEP1 完成：去重后原子声明=%s，输出=%s", len(merged), cfg.display_path(output_path))
    return output_path, len(merged), failed_files


def judge_claims_step(
    cfg: AppConfig,
    claims_path: Path,
    output_path: Path,
    logger: logging.Logger,
) -> Tuple[Path, int]:
    logger.info("STEP2 开始：官方融合+冲突裁决。输入=%s", cfg.display_path(claims_path))
    claim_rows = _read_jsonl(claims_path)
    claims = [_to_atomic_claim(x) for x in claim_rows]
    official_retriever = OfficialEvidenceRetriever(cfg, logger=logger)
    topic_seed_map = {}
    for topic in ("航班", "住宿", "路线", "安全"):
        seed = official_retriever.retrieve_topic_official(topic, date_hint="2026-03-02")
        topic_seed_map[topic] = seed
        logger.info("官方先行基线 topic=%s evidence=%s", topic, len(seed))

    def _resolver_with_official_first(claim: AtomicClaim):
        seeds = topic_seed_map.get(claim.topic, [])
        claim_hits = official_retriever.retrieve_for_claim(claim)
        merged = []
        seen = set()
        for item in seeds + claim_hits:
            k = (item.publisher, item.title, item.url)
            if k in seen:
                continue
            seen.add(k)
            merged.append(item)
            if len(merged) >= 3:
                break
        return merged

    stats = official_retriever.get_stats()
    logger.info("官方检索统计: %s", stats)
    if stats.get("mcp_queries", 0) == 0 and stats.get("http_queries", 0) == 0 and stats.get("cache_hits", 0) == 0:
        logger.warning(
            "官方检索通道未生效（MCP/HTTP/缓存均为0）。建议配置 MCP_SEARCH_COMMAND 或 OFFICIAL_SEARCH_ENDPOINT，"
            "否则裁决将全部降级为低信度。"
        )
    community_judged = build_judged_claims(claims, official_resolver=_resolver_with_official_first)
    news_first_judged = _build_news_first_judged(claims, topic_seed_map)
    if news_first_judged:
        existing_questions = {x.question for x in news_first_judged}
        supplemental = [x for x in community_judged if x.question not in existing_questions]
        judged = news_first_judged + supplemental
        logger.info("新闻先行模式启用：官方主结论=%s，群聊补充=%s", len(news_first_judged), len(supplemental))
    else:
        judged = community_judged
        logger.warning("新闻先行未命中官方证据，回退为群聊先行裁决。")
    _write_jsonl(output_path, [asdict(x) for x in judged])
    logger.info("STEP2 完成：结论条目=%s，输出=%s", len(judged), cfg.display_path(output_path))
    return output_path, len(judged)


def report_step(
    cfg: AppConfig,
    judged_path: Path,
    logger: logging.Logger,
) -> Tuple[Path, Path, int]:
    logger.info("STEP3 开始：生成 Q&A + 简报。输入=%s", cfg.display_path(judged_path))
    rows = _read_jsonl(judged_path)
    judged = [_to_judged_claim(x) for x in rows]
    qa_path, brief_path = save_advisory_reports(cfg, judged)
    logger.info(
        "STEP3 完成：Q&A=%s, 简报=%s, 条目=%s",
        cfg.display_path(qa_path),
        cfg.display_path(brief_path),
        len(judged),
    )
    return qa_path, brief_path, len(judged)


__all__ = ["extract_claims_step", "judge_claims_step", "report_step"]
