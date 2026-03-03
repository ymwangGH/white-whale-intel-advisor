import csv
import hashlib
import re
from collections import defaultdict
from typing import Callable
from typing import Dict, Iterable, List

from langchain_community.document_loaders import CSVLoader
from langchain_core.documents import Document

from intel_advisor.models import AtomicClaim, JudgedClaim, OfficialEvidence, RawMessage

LOW_VALUE_PATTERNS = [
    r"^\[表情\]$",
    r"^哈哈+$",
    r"^收到$",
    r"^ok$",
    r"^好的$",
    r"^嗯+$",
    r"^早上好$",
    r"^晚安$",
    r"^谢谢$",
    r"^打卡$",
]

CSV_CANDIDATE_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "gbk")


def _normalize_headers(fieldnames: List[str]) -> Dict[str, str]:
    mapping = {c.lower(): c for c in fieldnames}
    required_map: Dict[str, str] = {}
    for expect in ("sender", "time", "content"):
        if expect in mapping:
            required_map[mapping[expect]] = expect
        elif expect.capitalize() in fieldnames:
            required_map[expect.capitalize()] = expect
    if set(required_map.values()) != {"sender", "time", "content"}:
        raise ValueError(
            "CSV 列名需包含 Sender/Time/Content（不区分大小写），"
            f"当前列名: {fieldnames}"
        )
    return required_map


def load_csv_with_langchain(csv_path: str) -> List[Document]:
    last_err: Exception | None = None
    for enc in CSV_CANDIDATE_ENCODINGS:
        try:
            loader = CSVLoader(file_path=csv_path, encoding=enc)
            return loader.load()
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(
        f"LangChain CSVLoader 无法读取文件: {csv_path}，已尝试编码: {CSV_CANDIDATE_ENCODINGS}"
    ) from last_err


def load_and_standardize_df(csv_path: str) -> List[Dict[str, str]]:
    last_err: Exception | None = None
    for enc in CSV_CANDIDATE_ENCODINGS:
        try:
            rows: List[Dict[str, str]] = []
            with open(csv_path, "r", encoding=enc, newline="") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    raise ValueError("CSV 文件为空或缺少表头。")
                header_map = _normalize_headers(list(reader.fieldnames))
                for r in reader:
                    row: Dict[str, str] = {}
                    for raw_name, std_name in header_map.items():
                        row[std_name] = str(r.get(raw_name, "") or "").strip()
                    rows.append(row)
            return rows
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(
        f"CSV 无法读取或表头不合法: {csv_path}，已尝试编码: {CSV_CANDIDATE_ENCODINGS}"
    ) from last_err


def is_low_value_content(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    for p in LOW_VALUE_PATTERNS:
        if re.match(p, s, re.IGNORECASE):
            return True
    if re.match(r"^[\W_]+$", s):
        return True
    if len(set(s)) <= 2 and len(s) >= 6:
        return True
    return False


def clean_high_value_df(rows: List[Dict[str, str]]) -> List[Dict[str, str]]:
    cleaned: List[Dict[str, str]] = []
    seen = set()
    for row in rows:
        sender = row.get("sender", "")
        tm = row.get("time", "")
        content = row.get("content", "")
        if is_low_value_content(content):
            continue
        key = f"{sender}|{tm}|{content}"
        if key in seen:
            continue
        seen.add(key)
        cleaned.append({"sender": sender, "time": tm, "content": content})
    return cleaned


def to_langchain_documents(rows: List[Dict[str, str]], source_file: str = "") -> List[Document]:
    docs: List[Document] = []
    for i, row in enumerate(rows):
        sender = row.get("sender", "")
        tm = row.get("time", "")
        content = row.get("content", "")
        text = f"发送者: {sender}\n时间: {tm}\n内容: {content}"
        docs.append(
            Document(
                page_content=text,
                metadata={
                    "sender": sender,
                    "time": tm,
                    "content": content,
                    "row_id": i,
                    "source_file": source_file,
                    "doc_id": hashlib.md5(
                        f"{source_file}|{sender}|{tm}|{content}".encode("utf-8")
                    ).hexdigest(),
                },
            )
        )
    return docs


def chunk_for_summary(docs: Iterable[Document], chunk_size: int = 80) -> List[str]:
    lines = []
    for d in docs:
        m = d.metadata
        source_file = m.get("source_file", "") or "未知文件"
        sender = m.get("sender", "")
        tm = m.get("time", "") or "缺失"
        row_id = m.get("row_id", "")
        raw_content = str(m.get("content", "")).replace("\n", "\\n")
        lines.append(
            f"[文件:{source_file}] [记录ID:{row_id}] [发送者:{sender}] [时间:{tm}] 原文: {raw_content}"
        )
    chunks: List[str] = []
    for i in range(0, len(lines), chunk_size):
        chunks.append("\n".join(lines[i : i + chunk_size]))
    return chunks


def _extract_field(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text)
    return (m.group(1).strip() if m else default)


def extracted_lines_to_documents(lines: List[str], fallback_source_file: str = "") -> List[Document]:
    docs: List[Document] = []
    for i, line in enumerate(lines):
        parts = [p.strip() for p in line.split(" - ", 2)]
        if len(parts) < 3:
            continue
        category = parts[0].strip().strip("[]")
        summary = parts[1]
        source_part = parts[2]

        source_file = _extract_field(r"文件=([^；\]]+)", source_part, fallback_source_file or "未知文件")
        sender = _extract_field(r"发送者=([^；\]]+)", source_part, "未知发送者")
        tm = _extract_field(r"时间=([^；\]]+)", source_part, "缺失")
        quote = _extract_field(r'原文引用="(.*?)"', source_part, "")

        page_content = (
            f"分类: {category}\n"
            f"摘要: {summary}\n"
            f"文件: {source_file}\n"
            f"发送者: {sender}\n"
            f"时间: {tm}\n"
            f"原文引用: {quote}"
        )
        doc_id = hashlib.md5(
            f"{source_file}|{category}|{summary}|{sender}|{tm}|{quote}".encode("utf-8")
        ).hexdigest()
        docs.append(
            Document(
                page_content=page_content,
                metadata={
                    "source_file": source_file,
                    "sender": sender,
                    "time": tm,
                    "category": category,
                    "summary": summary,
                    "content": quote,
                    "row_id": i,
                    "doc_id": doc_id,
                },
            )
        )
    return docs


def load_extracted_lines_from_summary_md(md_path: str) -> List[str]:
    lines: List[str] = []
    with open(md_path, "r", encoding="utf-8") as f:
        for raw in f:
            s = raw.strip()
            m = re.match(r"^\d+\.\s+(.*)$", s)
            if not m:
                continue
            item = m.group(1).strip()
            if item.startswith("[") and " - " in item:
                lines.append(item)
    return lines


TOPIC_PRIORITY = {"航班": 0, "住宿": 1, "路线": 2, "安全": 3, "物资": 4, "领保": 5, "未知": 9}


def build_raw_messages(rows: List[Dict[str, str]], source_file: str) -> List[RawMessage]:
    messages: List[RawMessage] = []
    for r in rows:
        content = str(r.get("content", "") or "").strip()
        if not content:
            continue
        messages.append(
            RawMessage(
                sender=str(r.get("sender", "") or "未知发送者").strip(),
                time=str(r.get("time", "") or "缺失").strip(),
                content=content,
                source_file=source_file,
            )
        )
    return messages


def chunk_messages_for_claims(messages: List[RawMessage], chunk_size: int = 50) -> List[str]:
    lines: List[str] = []
    for idx, m in enumerate(messages):
        lines.append(
            f"[记录ID:{idx}] [文件:{m.source_file}] [发送者:{m.sender}] "
            f"[时间:{m.time}] 原文: {m.content.replace(chr(10), ' ')}"
        )
    chunks: List[str] = []
    for i in range(0, len(lines), chunk_size):
        chunks.append("\n".join(lines[i : i + chunk_size]))
    return chunks


_CLAIM_NOISE_PATTERNS = [
    r"^[？?].*",
    r".*[？?]$",
    r"^有人吗$",
    r"^在路上$",
    r"^明天早上.*",
    r"^我改签了",
    r"^吓死",
    r"拉警报吓死",
]


def _is_low_value_claim(topic: str, claim_text: str, entity: str, location: str) -> bool:
    t = (claim_text or "").strip()
    if len(t) < 4:
        return True
    for p in _CLAIM_NOISE_PATTERNS:
        if re.search(p, t, re.IGNORECASE):
            return True
    if topic == "未知" and entity == "未知" and location == "未知" and "时间" not in t and "日" not in t:
        return True
    return False


def claims_from_dicts(items: List[Dict[str, str]]) -> List[AtomicClaim]:
    claims: List[AtomicClaim] = []
    for it in items:
        topic = str(it.get("topic", "未知") or "未知").strip()
        claim_text = str(it.get("claim_text", "") or "").strip()
        if not claim_text:
            continue
        entity = str(it.get("entity", "未知") or "未知").strip()
        location = str(it.get("location", "未知") or "未知").strip()
        if _is_low_value_claim(topic, claim_text, entity, location):
            continue
        time_scope = str(it.get("time_scope", "缺失") or "缺失").strip()
        polarity = str(it.get("polarity", "uncertain") or "uncertain").strip()
        source_type = str(it.get("source_type", "unknown") or "unknown").strip()
        source_file = str(it.get("source_file", "未知") or "未知").strip()
        sender = str(it.get("sender", "未知发送者") or "未知发送者").strip()
        evidence_quote = str(it.get("evidence_quote", "") or "").strip()

        claim_id = hashlib.md5(
            f"{topic}|{claim_text}|{entity}|{location}|{time_scope}|{polarity}".encode("utf-8")
        ).hexdigest()
        claims.append(
            AtomicClaim(
                claim_id=claim_id,
                topic=topic,
                claim_text=claim_text,
                entity=entity,
                location=location,
                time_scope=time_scope,
                polarity=polarity,
                source_type=source_type,
                source_file=source_file,
                evidence_from_chat=[evidence_quote] if evidence_quote else [],
                supporting_senders=[sender] if sender else [],
            )
        )
    return claims


def aggregate_claims(claims: List[AtomicClaim]) -> List[AtomicClaim]:
    merged: Dict[str, AtomicClaim] = {}
    for c in claims:
        if c.claim_id not in merged:
            merged[c.claim_id] = c
            continue
        m = merged[c.claim_id]
        for e in c.evidence_from_chat:
            if e and e not in m.evidence_from_chat:
                m.evidence_from_chat.append(e)
        for s in c.supporting_senders:
            if s and s not in m.supporting_senders:
                m.supporting_senders.append(s)
    return sorted(
        merged.values(),
        key=lambda x: (TOPIC_PRIORITY.get(x.topic, 9), -len(x.supporting_senders), x.claim_text),
    )


def detect_conflicts(claims: List[AtomicClaim]) -> Dict[str, List[str]]:
    by_slot: Dict[tuple, List[AtomicClaim]] = defaultdict(list)
    for c in claims:
        slot = (c.topic, c.entity, c.location, c.time_scope)
        by_slot[slot].append(c)

    conflict_map: Dict[str, List[str]] = defaultdict(list)
    for _, items in by_slot.items():
        polarities = {x.polarity for x in items if x.polarity in {"positive", "negative"}}
        if len(polarities) < 2:
            continue
        all_texts = [x.claim_text for x in items]
        for c in items:
            conflict_map[c.claim_id] = [x for x in all_texts if x != c.claim_text][:3]
    return conflict_map


def _judge_level(
    claim: AtomicClaim,
    official_evidence: List[OfficialEvidence],
    conflict_notes: List[str],
) -> tuple[str, str, str]:
    has_t1 = any(e.source_tier == "T1" for e in official_evidence)
    has_t2 = any(e.source_tier == "T2" for e in official_evidence)
    sender_count = len(set(claim.supporting_senders))
    conflict = bool(conflict_notes)

    if has_t1 and not conflict:
        return "成立", "高", "已找到官方同向依据，且群内没有明显冲突。"
    if has_t1 and conflict:
        return "部分成立", "中", "有官方依据，但群内存在相反反馈，需按最新通告动态更新。"
    if has_t2 and sender_count >= 2 and not conflict:
        return "部分成立", "中", "有权威媒体与群内多源支持，但缺少直接官方闭环。"
    if sender_count >= 3 and not conflict:
        return "待核实", "中", "群内多位独立反馈一致，但缺少官方明确信息。"
    if conflict:
        return "待核实", "低", "同主题存在互相冲突的信息，当前不宜给出确定结论。"
    return "待核实", "低", "证据量不足或来源单一。"


def canonical_topic_question(topic: str) -> str:
    qmap = {
        "航班": "迪拜/阿布扎比现在到底能不能飞？",
        "住宿": "滞留住宿支持现在有吗？迪拜和阿布扎比有何差异？",
        "路线": "目前经阿曼等路线撤离是否可行？风险和成本如何？",
        "安全": "阿布扎比和迪拜本地安全态势如何？",
        "物资": "日常生活与物资供应是否受影响？",
        "领保": "使领馆与领保渠道目前能提供哪些支持？",
    }
    return qmap.get(topic, "当前最需要关注的情况是什么？")


def _default_action_advice(topic: str, confidence: str) -> str:
    if confidence == "低":
        return "先不执行高成本动作，等待官方二次确认后再决策。"
    if topic == "航班":
        return "优先以航司官网/App和机场公告为准，避免仅凭群消息前往机场。"
    if topic == "住宿":
        return "向酒店前台出示航班异常证明并留存邮件/短信截图。"
    if topic == "路线":
        return "先确认边境与中转地实时政策，再做跨境行程。"
    if topic == "安全":
        return "减少夜间外出，开启官方预警通知并关注本地使领馆提醒。"
    return "结合官方通知与群内实测，优先执行低风险方案。"


def build_judged_claims(
    claims: List[AtomicClaim],
    official_resolver: Callable[[AtomicClaim], List[OfficialEvidence]],
) -> List[JudgedClaim]:
    conflict_map = detect_conflicts(claims)
    judged: List[JudgedClaim] = []

    for c in claims:
        official = official_resolver(c)
        conflicts = conflict_map.get(c.claim_id, [])
        judgement, confidence, why = _judge_level(c, official, conflicts)
        loc, top = c.location, c.topic
        if loc == "未知" or top == "未知":
            question = canonical_topic_question(top)
        else:
            question = f"{loc}的{top}目前如何？"
        judged.append(
            JudgedClaim(
                claim_id=c.claim_id,
                topic=c.topic,
                question=question,
                judgement=judgement,
                confidence=confidence,
                claim_text=c.claim_text,
                why=why,
                action_advice=_default_action_advice(c.topic, confidence),
                official_evidence=official,
                community_evidence=c.evidence_from_chat[:3],
                conflict_notes=conflicts,
            )
        )
    return sorted(
        judged,
        key=lambda x: (
            TOPIC_PRIORITY.get(x.topic, 9),
            {"高": 0, "中": 1, "低": 2}.get(x.confidence, 9),
            x.question,
        ),
    )
