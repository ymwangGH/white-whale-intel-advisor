import json
from typing import Dict, List

from langchain_core.prompts import ChatPromptTemplate

from intel_advisor.config import AppConfig
from intel_advisor.llm_factory import create_chat_llm


EXTRACT_PROMPT = ChatPromptTemplate.from_template(
    """你是一名信息分析员，负责从群聊记录中提取“高价值信息”。
目标：
1) 过滤寒暄、客套、纯表情、重复灌水、无事实依据的闲聊。
2) 重点识别并提取以下类别（若存在）：
   - 航班变动
   - 边境政策
   - 安全预警
   - 互助资源（拼车、住宿、应急联系人、物资渠道等）
3) 仅输出有事实价值、可执行的信息。
输出格式（每条一行）：
[分类] - [核心内容摘要] - [出处：文件=xxx；发送者=xxx；时间=xxx（缺失则写“缺失”）；原文引用="逐字完整引用原文内容"]
若本批次无高价值信息，仅输出：无
聊天记录如下：
{chunk}
"""
)


class ValuableInfoExtractor:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.llm = create_chat_llm(cfg)

    def extract_from_chunks(self, chunks: List[str]) -> List[str]:
        results: List[str] = []
        for ch in chunks:
            chain = EXTRACT_PROMPT | self.llm
            resp = chain.invoke({"chunk": ch})
            text = (resp.content or "").strip()
            if not text or text == "无":
                continue
            for line in text.splitlines():
                line = line.strip()
                if not line or line == "无":
                    continue
                if line.startswith("[") and " - " in line:
                    results.append(line)
        seen = set()
        uniq = []
        for x in results:
            if x in seen:
                continue
            seen.add(x)
            uniq.append(x)
        return uniq


CLAIM_EXTRACT_PROMPT = ChatPromptTemplate.from_template(
    """你是一名危机信息核验分析员。请从聊天记录中提取“原子事实声明（Atomic Claim）”。
抽取规则：
1) 一条声明只包含一个事实。
2) 仅抽取与这些主题相关的事实：航班、住宿、路线、安全、物资、领保。
3) 不要输出寒暄、情绪表达、主观推测。
4) 如果内容明显是“官方发布/航司公告/政府通告”，source_type 填 official。
5) 如果是群友实测/亲历反馈，source_type 填 community。
6) 如果是媒体报道转述，source_type 填 media。
7) 若无法判断，source_type 填 unknown。
8) polarity 只允许: positive / negative / uncertain。
9) topic 只允许: 航班 / 住宿 / 路线 / 安全 / 物资 / 领保。
输出格式：
- 仅输出 JSON Lines（每行一个 JSON 对象），不要输出额外说明。
- JSON 字段必须完整包含：
  topic, claim_text, entity, location, time_scope, polarity, source_type,
  sender, message_time, source_file, evidence_quote
输入聊天记录：
{chunk}
"""
)


class AtomicClaimExtractor:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.llm = create_chat_llm(cfg)

    @staticmethod
    def _sanitize_claim(item: Dict[str, str]) -> Dict[str, str]:
        required = {
            "topic": "未知",
            "claim_text": "未知",
            "entity": "未知",
            "location": "未知",
            "time_scope": "缺失",
            "polarity": "uncertain",
            "source_type": "unknown",
            "sender": "未知",
            "message_time": "缺失",
            "source_file": "未知",
            "evidence_quote": "",
        }
        out: Dict[str, str] = {}
        for k, default_v in required.items():
            out[k] = str(item.get(k, default_v) or default_v).strip()
        if out["topic"] not in {"航班", "住宿", "路线", "安全", "物资", "领保"}:
            out["topic"] = "未知"
        if out["polarity"] not in {"positive", "negative", "uncertain"}:
            out["polarity"] = "uncertain"
        if out["source_type"] not in {"official", "community", "media", "unknown"}:
            out["source_type"] = "unknown"
        return out

    def extract_atomic_claims_from_chunks(self, chunks: List[str], progress_callback=None) -> List[Dict[str, str]]:
        chain = CLAIM_EXTRACT_PROMPT | self.llm
        claims: List[Dict[str, str]] = []
        total = len(chunks)
        for idx, ch in enumerate(chunks, start=1):
            if progress_callback:
                progress_callback("start", idx, total, 0)
            try:
                resp = chain.invoke({"chunk": ch})
                text = (resp.content or "").strip()
            except Exception:
                if progress_callback:
                    progress_callback("error", idx, total, 0)
                continue
            if not text:
                if progress_callback:
                    progress_callback("empty", idx, total, 0)
                continue
            parsed_count = 0
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                claims.append(self._sanitize_claim(obj))
                parsed_count += 1
            if progress_callback:
                progress_callback("done", idx, total, parsed_count)

        seen = set()
        uniq: List[Dict[str, str]] = []
        for c in claims:
            key = (
                c["topic"],
                c["claim_text"],
                c["entity"],
                c["location"],
                c["time_scope"],
                c["sender"],
                c["message_time"],
                c["source_file"],
            )
            if key in seen:
                continue
            seen.add(key)
            uniq.append(c)
        return uniq
