from collections import Counter
from typing import Dict, List, Tuple

from intel_advisor.models import JudgedClaim

HARD_TOPIC_ORDER = ["航班", "住宿", "撤离", "安全", "领保", "物资", "其他"]
LOW_VALUE_TEXT_PATTERNS = [
    "f1",
    "赛道",
    "车道",
    "有空位",
    "拼车吗",
    "有人吗",
    "在路上",
    "明天早上",
    "吓死",
    "拉警报吓死",
]


def topic_alias(topic: str) -> str:
    mapping = {
        "航班": "航班",
        "住宿": "住宿",
        "路线": "撤离",
        "撤离": "撤离",
        "安全": "安全",
        "物资": "物资",
        "领保": "领保",
    }
    return mapping.get(topic, "其他")


def canonical_question(topic: str, text: str) -> str:
    t = (text or "").strip()
    tp = topic_alias(topic)
    if tp == "航班":
        if any(x in t for x in ("取消", "改签", "延误", "停航", "关闭", "放行", "起飞")):
            return "迪拜/阿布扎比航班取消与放行趋势如何？"
        return "迪拜/阿布扎比现在到底能不能飞？"
    if tp == "住宿":
        if any(x in t for x in ("证明", "邮件", "短信", "材料", "前台", "报销", "续住")):
            return "滞留旅客申请住宿支持需要哪些材料？政策如何落地？"
        return "滞留住宿支持现在有吗？迪拜和阿布扎比有何差异？"
    if tp == "撤离":
        return "目前经阿曼等路线撤离是否可行？风险和成本如何？"
    if tp == "安全":
        return "阿布扎比和迪拜本地安全态势如何？"
    if tp == "物资":
        return "日常生活与物资供应是否受影响？"
    if tp == "领保":
        return "使领馆与领保渠道目前能提供哪些支持？"
    return "当前最需要关注的情况是什么？"


def _is_high_value_claim(topic: str, text: str) -> bool:
    s = (text or "").strip().lower()
    if len(s) < 6:
        return False
    if any(p in s for p in LOW_VALUE_TEXT_PATTERNS):
        return False
    tp = topic_alias(topic)
    if tp == "航班":
        return any(k in s for k in ["航班", "机场", "停航", "取消", "改签", "放行", "起飞", "落地"])
    if tp == "住宿":
        return any(k in s for k in ["住宿", "酒店", "免费", "续住", "报销", "前台", "证明", "取消邮件"])
    if tp == "撤离":
        if "阿曼" not in s:
            return False
        return any(
            k in s
            for k in ["边境", "海关", "通关", "撤离", "路线", "出境", "转机", "包车", "价格", "费用", "签证", "关闭", "开放", "可行"]
        )
    if tp == "安全":
        return any(k in s for k in ["爆炸", "导弹", "警报", "伤亡", "风险", "安全", "领空", "袭击"])
    if tp == "物资":
        return any(k in s for k in ["物资", "超市", "商店", "药", "供应", "抢购", "价格"])
    if tp == "领保":
        return any(k in s for k in ["使馆", "领保", "领事", "热线", "登记", "大使馆"])
    return False


def _best_confidence(values: List[str]) -> str:
    if "高" in values:
        return "高"
    if "中" in values:
        return "中"
    return "低"


def _best_judgement(values: List[str]) -> str:
    if "成立" in values:
        return "成立"
    if "部分成立" in values:
        return "部分成立"
    return "待核实"


def _score_pool_item(item: Dict) -> int:
    conf_score = {"高": 8, "中": 5, "低": 2}.get(item["confidence"], 1)
    official_score = min(len(item["official_evidence"]), 3) * 4
    community_score = min(len(item["community_evidence"]), 3)
    conflict_penalty = min(len(item["conflict_notes"]), 2) * 2
    hard_topic_bonus = 3 if item["topic"] in {"航班", "住宿", "撤离", "安全"} else 0
    return conf_score + official_score + community_score + hard_topic_bonus - conflict_penalty


def build_editor_pool(judged_claims: List[JudgedClaim]) -> List[Dict]:
    pool: Dict[Tuple[str, str], Dict] = {}
    for jc in judged_claims:
        topic = topic_alias(jc.topic)
        if not _is_high_value_claim(topic, jc.claim_text):
            continue
        question = canonical_question(jc.topic, jc.claim_text)
        key = (topic, question)
        if key not in pool:
            pool[key] = {
                "topic": topic,
                "question": question,
                "claims": [],
                "confidences": [],
                "judgements": [],
                "official_evidence": [],
                "community_evidence": [],
                "conflict_notes": [],
                "action_advice": [],
            }
        g = pool[key]
        g["claims"].append(jc.claim_text)
        g["confidences"].append(jc.confidence)
        g["judgements"].append(jc.judgement)
        g["official_evidence"].extend(jc.official_evidence)
        g["community_evidence"].extend([x for x in jc.community_evidence if x])
        g["conflict_notes"].extend([x for x in jc.conflict_notes if x])
        if jc.action_advice:
            g["action_advice"].append(jc.action_advice)

    items: List[Dict] = []
    for _, g in pool.items():
        claim_counter = Counter(g["claims"])
        core_claims = [x for x, _ in claim_counter.most_common(2)]
        official_unique = []
        seen_official = set()
        for oe in g["official_evidence"]:
            k = (oe.publisher, oe.title, oe.url)
            if k in seen_official:
                continue
            seen_official.add(k)
            official_unique.append(oe)
        community_unique = []
        seen_comm = set()
        for c in g["community_evidence"]:
            if c in seen_comm:
                continue
            seen_comm.add(c)
            community_unique.append(c)
        conflict_unique = []
        seen_conf = set()
        for c in g["conflict_notes"]:
            if c in seen_conf:
                continue
            seen_conf.add(c)
            conflict_unique.append(c)
        action = g["action_advice"][0] if g["action_advice"] else "等待官方确认后再执行高成本动作。"
        item = {
            "topic": g["topic"],
            "question": g["question"],
            "claim_text": "；".join(core_claims) if core_claims else "暂无稳定结论",
            "confidence": _best_confidence(g["confidences"]),
            "judgement": _best_judgement(g["judgements"]),
            "official_evidence": official_unique[:3],
            "community_evidence": community_unique[:3],
            "conflict_notes": conflict_unique[:2],
            "action_advice": action,
        }
        item["score"] = _score_pool_item(item)
        items.append(item)
    return sorted(
        items,
        key=lambda x: (
            HARD_TOPIC_ORDER.index(x["topic"]) if x["topic"] in HARD_TOPIC_ORDER else 99,
            -x["score"],
        ),
    )


def select_balanced_questions(pool_items: List[Dict], max_n: int = 10) -> List[Dict]:
    must_topics = ["航班", "住宿", "撤离", "安全"]
    selected: List[Dict] = []
    used = set()
    for tp in must_topics:
        for x in pool_items:
            k = (x["topic"], x["question"])
            if x["topic"] == tp and k not in used:
                selected.append(x)
                used.add(k)
                break
    for x in pool_items:
        if len(selected) >= max_n:
            break
        k = (x["topic"], x["question"])
        if k in used:
            continue
        selected.append(x)
        used.add(k)
    for tp in must_topics:
        if len(selected) >= max_n:
            break
        if any(x["topic"] == tp for x in selected):
            continue
        placeholder = {
            "topic": tp,
            "question": canonical_question(tp, ""),
            "claim_text": f"{tp}暂无可发布的高质量结论，建议等待官方进一步通告。",
            "confidence": "低",
            "judgement": "待核实",
            "official_evidence": [],
            "community_evidence": [],
            "conflict_notes": [],
            "action_advice": "先不执行高成本动作，等待官方二次确认后再决策。",
            "score": -1,
        }
        selected.append(placeholder)
    return selected[:max_n]
