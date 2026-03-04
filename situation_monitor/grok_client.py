"""
xAI / Grok 客户端。
支持三种模式：
  - search_x(query)      : 通过 x_search 工具检索 X 上的实时帖文，支持官方账号定向过滤
  - search_web(query)    : 通过 web_search 工具检索公开网页
  - fact_check(claim)    : 让 Grok 对一条声明进行事实核查
所有方法在 API 不可用时返回空值，不抛出异常。
使用 xAI /v1/responses 端点（非 /v1/chat/completions）。
"""

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

from situation_monitor.config import SituationConfig
from situation_monitor.models import SituationSignal

_XAI_BASE = "https://api.x.ai/v1"
_RESPONSES_URL = f"{_XAI_BASE}/responses"

# 地缘政治官方 X 账号，替换旧版 UAE 航空账号
_OFFICIAL_HANDLES = [
    # 美国
    "realDonaldTrump", "POTUS", "SecRubio", "StateDept", "WhiteHouse",
    # 伊朗
    "khamenei_ir", "Iran_MFA", "Araghchi_MFA", "IRIRPres",
    # 以色列
    "IsraeliPM", "IDF", "IsraelMFA", "Israel_katz",
    # 中国
    "MFA_China", "SpokespersonCHN",
    # 俄罗斯
    "mfa_russia", "Kremlin_E",
    # 联合国
    "UN", "antonioguterres", "IAEAorg",
]

# handle -> (actor_name, actor_country, signal_type)
# 用于自动推断信号的行为者元数据与类型
_HANDLE_META: Dict[str, tuple] = {
    "realDonaldTrump":  ("Donald Trump",        "US",    "leader_statement"),
    "POTUS":            ("US President",          "US",    "leader_statement"),
    "SecRubio":         ("Marco Rubio",           "US",    "diplomatic_statement"),
    "StateDept":        ("US State Department",   "US",    "diplomatic_statement"),
    "WhiteHouse":       ("White House",           "US",    "official_statement"),
    "khamenei_ir":      ("Ali Khamenei",          "Iran",  "leader_statement"),
    "Iran_MFA":         ("Iran MFA",              "Iran",  "diplomatic_statement"),
    "Araghchi_MFA":     ("Abbas Araghchi",        "Iran",  "diplomatic_statement"),
    "IRIRPres":         ("Iran Presidency",       "Iran",  "official_statement"),
    "IsraeliPM":        ("Benjamin Netanyahu",    "Israel","leader_statement"),
    "IDF":              ("IDF",                   "Israel","military_report"),
    "IsraelMFA":        ("Israel MFA",            "Israel","diplomatic_statement"),
    "Israel_katz":      ("Israel Katz",           "Israel","diplomatic_statement"),
    "MFA_China":        ("China MFA",             "China", "diplomatic_statement"),
    "SpokespersonCHN":  ("China MFA Spokesperson","China", "diplomatic_statement"),
    "mfa_russia":       ("Russia MFA",            "Russia","diplomatic_statement"),
    "Kremlin_E":        ("Kremlin",               "Russia","official_statement"),
    "UN":               ("United Nations",        "UN",    "official_statement"),
    "antonioguterres":  ("António Guterres",      "UN",    "diplomatic_statement"),
    "IAEAorg":          ("IAEA",                  "UN",    "official_statement"),
}


def _make_signal_id(title: str, url: str) -> str:
    return hashlib.md5(f"{title}|{url}".encode("utf-8")).hexdigest()[:16]


def _infer_actor_meta(url: str, hint_handles: List[str]) -> tuple:
    """
    根据 URL 或 hint_handles 推断 (actor_name, actor_country, signal_type)。
    无法推断时返回空字符串三元组。
    """
    url_lower = url.lower()
    # 先从 URL 中尝试匹配 x.com/twitter.com handle
    for handle, (name, country, stype) in _HANDLE_META.items():
        if f"/{handle.lower()}" in url_lower:
            return name, country, stype
    # 再从 hint_handles 中匹配（适用于非 X 平台 URL）
    for handle in hint_handles:
        meta = _HANDLE_META.get(handle)
        if meta:
            return meta
    return "", "", ""


def _parse_citations(response_body: Dict[str, Any]) -> List[Dict[str, str]]:
    """从 xAI Responses API 响应中提取 citations 列表。"""
    citations: List[Dict[str, str]] = []
    for item in response_body.get("citations", []) or []:
        url = str(item.get("url", "")).strip()
        title = str(item.get("title", "")).strip()
        if url:
            citations.append({"url": url, "title": title})
    return citations


def _response_text(response_body: Dict[str, Any]) -> str:
    for item in response_body.get("output", []) or []:
        if item.get("type") == "message":
            for block in item.get("content", []) or []:
                if block.get("type") == "output_text":
                    return str(block.get("text", ""))
    return ""


class GrokClient:
    def __init__(self, cfg: SituationConfig, logger: Optional[logging.Logger] = None):
        self.cfg = cfg
        self.logger = logger or logging.getLogger(__name__)
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bearer {cfg.GROK_API_KEY}",
                "Content-Type": "application/json",
            }
        )

    def _post(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        import time
        model = payload.get("model", "?")
        tools = [t.get("type", "?") for t in (payload.get("tools") or [])]
        self.logger.info(
            "  Grok API 请求 | model=%s | tools=%s",
            model, tools
        )
        t0 = time.time()
        try:
            resp = self._session.post(
                _RESPONSES_URL,
                json=payload,
                timeout=self.cfg.REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            body = resp.json()
            elapsed = time.time() - t0
            self.logger.info(
                "  Grok API 响应 | 耗时=%.1fs | HTTP=%d | citations=%d",
                elapsed, resp.status_code, len(body.get("citations", []) or [])
            )
            return body
        except Exception as exc:
            elapsed = time.time() - t0
            self.logger.warning(
                "  Grok API 失败 | 耗时=%.1fs | 错误: %s",
                elapsed, exc
            )
            return None

    def _signals_from_response(
        self,
        body: Optional[Dict[str, Any]],
        source_tier: str,
        signal_type: str,
        fallback_text: str = "",
        allowed_handles: Optional[List[str]] = None,
    ) -> List[SituationSignal]:
        if not body:
            return []
        text = _response_text(body) or fallback_text
        citations = _parse_citations(body)
        signals: List[SituationSignal] = []
        seen: set = set()
        for c in citations:
            url = c["url"]
            if url in seen:
                continue
            seen.add(url)
            title = c.get("title") or url
            sid = _make_signal_id(title, url)

            # 尝试从 URL 匹配官方账号元数据
            actor_name, actor_country, inferred_type = _infer_actor_meta(
                url, allowed_handles or []
            )
            effective_type = inferred_type or signal_type

            signals.append(
                SituationSignal(
                    signal_id=sid,
                    title=title,
                    url=url,
                    content=text[:400] if not signals else "",
                    published_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    source_tier=source_tier,
                    signal_type=effective_type,
                    trust_level="unconfirmed",
                    source_name="X / Grok",
                    actor_name=actor_name,
                    actor_country=actor_country,
                    platform="X",
                )
            )
        if not signals and text.strip():
            sid = _make_signal_id(text[:80], "grok-summary")
            signals.append(
                SituationSignal(
                    signal_id=sid,
                    title=f"Grok 摘要: {text[:80]}",
                    url="",
                    content=text[:800],
                    published_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    source_tier=source_tier,
                    signal_type=signal_type,
                    trust_level="unconfirmed",
                    source_name="Grok",
                    platform="Grok-Summary",
                )
            )
        return signals

    def search_x(
        self,
        query: str,
        from_date: Optional[str] = None,
        allowed_handles: Optional[List[str]] = None,
    ) -> List[SituationSignal]:
        """
        通过 x_search 工具检索 X 帖文，返回 SituationSignal 列表。

        allowed_handles 既作为 API 前置过滤条件（xAI allowed_x_handles），
        也用于事后推断信号的 actor_name/actor_country/signal_type。
        """
        if not self.cfg.grok_enabled:
            return []

        all_handles = list(dict.fromkeys(
            (allowed_handles or []) + _OFFICIAL_HANDLES
        ))

        tool: Dict[str, Any] = {"type": "x_search"}
        filters: Dict[str, Any] = {}
        if from_date:
            filters["from_date"] = from_date
        # 优先使用调用方传入的具体账号进行精准过滤
        if allowed_handles:
            filters["allowed_x_handles"] = allowed_handles[:10]
        if filters:
            tool["filters"] = filters

        handle_hint = ""
        if allowed_handles:
            handle_hint = f"重点追踪以下官方账号的发言：{', '.join('@' + h for h in allowed_handles[:6])}。"

        payload = {
            "model": self.cfg.GROK_SEARCH_MODEL,
            "input": [
                {
                    "role": "user",
                    "content": (
                        f"请搜索 X（Twitter/X）上关于以下主题的最新外交/军事/政治表态。"
                        f"{handle_hint}"
                        f"优先提取政府官员、军方、国际组织的直接表态与官方声明，"
                        f"并用中文摘要形式列出每条关键表态（含发言人+核心内容）。"
                        f"\n\n查询主题：{query}"
                    ),
                }
            ],
            "tools": [tool],
        }

        self.logger.info("Grok x_search: %s（handles=%s）", query, allowed_handles)
        body = self._post(payload)
        signals = self._signals_from_response(
            body, "X-unverified", "diplomatic_statement",
            allowed_handles=all_handles,
        )
        # 命中官方账号白名单的信号升级为 X-verified
        for s in signals:
            if any(h.lower() in s.url.lower() for h in all_handles):
                s.source_tier = "X-verified"
                s.trust_level = "confirmed"
        self.logger.info("Grok x_search 返回 %d 条信号", len(signals))
        return signals

    def search_web(self, query: str) -> List[SituationSignal]:
        """通过 web_search 工具检索公开网页，返回 SituationSignal 列表。"""
        if not self.cfg.grok_enabled:
            return []

        payload = {
            "model": self.cfg.GROK_SEARCH_MODEL,
            "input": [
                {
                    "role": "user",
                    "content": (
                        f"请搜索最新新闻，聚焦官方通告与权威媒体来源，"
                        f"用中文摘要形式总结关键事实，并列出引用链接。\n\n查询主题：{query}"
                    ),
                }
            ],
            "tools": [{"type": "web_search"}],
        }

        self.logger.info("Grok web_search: %s", query)
        body = self._post(payload)
        signals = self._signals_from_response(body, "T3", "official_statement")
        self.logger.info("Grok web_search 返回 %s 条信号", len(signals))
        return signals

    def fact_check(self, claim_text: str) -> Dict[str, str]:
        """
        对一条声明进行事实核查。
        返回 {"verdict": "confirmed|refuted|unverified", "reasoning": "...", "sources": "..."}
        """
        if not self.cfg.grok_enabled:
            return {"verdict": "unverified", "reasoning": "Grok 未配置", "sources": ""}

        payload = {
            "model": self.cfg.GROK_SEARCH_MODEL,
            "input": [
                {
                    "role": "user",
                    "content": (
                        "请基于 X 平台上的实时信息与公开新闻，对以下声明进行事实核查。"
                        "输出 JSON，字段：verdict（confirmed/refuted/unverified）、"
                        "reasoning（中文说明，不超过 200 字）、sources（引用来源，逗号分隔）。"
                        f"\n\n待核查声明：{claim_text}"
                    ),
                }
            ],
            "tools": [{"type": "x_search"}, {"type": "web_search"}],
        }

        self.logger.info("Grok fact_check: %s", claim_text[:60])
        body = self._post(payload)
        if not body:
            return {"verdict": "unverified", "reasoning": "API 无响应", "sources": ""}

        text = _response_text(body)
        try:
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                parsed = json.loads(text[start:end])
                return {
                    "verdict": str(parsed.get("verdict", "unverified")),
                    "reasoning": str(parsed.get("reasoning", "")),
                    "sources": str(parsed.get("sources", "")),
                }
        except Exception:
            pass
        return {"verdict": "unverified", "reasoning": text[:200], "sources": ""}


__all__ = ["GrokClient"]
