import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests

from intel_advisor.config import AppConfig
from intel_advisor.mcp_search_client import McpSearchClient
from intel_advisor.models import AtomicClaim, OfficialEvidence


class OfficialEvidenceRetriever:
    def __init__(self, cfg: AppConfig, logger: Optional[logging.Logger] = None):
        self.cfg = cfg
        self.logger = logger
        self.whitelist = self._load_whitelist(cfg.OFFICIAL_SOURCE_CONFIG)
        self.local_cache_path = cfg.EVIDENCE_DIR / "official_evidence_cache.jsonl"
        self.mcp_search_client = McpSearchClient.from_env(timeout_sec=cfg.REQUEST_TIMEOUT)
        self.live_search_endpoint = os.getenv("OFFICIAL_SEARCH_ENDPOINT", "").strip()
        self.live_search_enabled = bool(self.live_search_endpoint)
        self.strict_whitelist = os.getenv("OFFICIAL_WHITELIST_STRICT", "0").strip().lower() in {"1", "true", "yes"}
        self.stats = {
            "cache_hits": 0,
            "mcp_queries": 0,
            "mcp_items": 0,
            "http_queries": 0,
            "http_items": 0,
            "whitelist_pass": 0,
            "topic_prefetch_queries": 0,
        }

    def _log(self, msg: str, *args) -> None:
        if self.logger:
            self.logger.info(msg, *args)

    @staticmethod
    def _load_whitelist(path: Path) -> Dict[str, Dict[str, str]]:
        if not path.exists():
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            sources = data.get("sources", [])
        except Exception:
            return {}

        result: Dict[str, Dict[str, str]] = {}
        for item in sources:
            domain = str(item.get("domain", "")).lower().strip()
            if not domain:
                continue
            result[domain] = {
                "publisher": str(item.get("publisher", domain)),
                "tier": str(item.get("tier", "T2")),
            }
        return result

    def _is_whitelisted(self, url: str) -> tuple[bool, str, str]:
        domain = urlparse(url).netloc.lower().strip()
        if domain.startswith("www."):
            domain = domain[4:]
        for allowed_domain, meta in self.whitelist.items():
            if domain == allowed_domain or domain.endswith(f".{allowed_domain}"):
                return True, meta["publisher"], meta["tier"]
        if self.strict_whitelist:
            return False, "未知来源", "T3"
        return True, (domain or "未知来源"), "T3"

    def _retrieve_from_local_cache(self, claim: AtomicClaim) -> List[OfficialEvidence]:
        if not self.local_cache_path.exists():
            return []
        keys = [claim.topic, claim.entity, claim.location]
        hits: List[OfficialEvidence] = []

        with open(self.local_cache_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except Exception:
                    continue
                text = " ".join([str(item.get("title", "")), str(item.get("quote", "")), str(item.get("tags", ""))])
                if not any(k and k in text for k in keys):
                    continue
                url = str(item.get("url", ""))
                ok, publisher, tier = self._is_whitelisted(url) if url else (False, "未知来源", "T3")
                if not ok:
                    continue
                hits.append(
                    OfficialEvidence(
                        source_tier=tier,
                        publisher=publisher,
                        title=str(item.get("title", "")),
                        url=url,
                        published_at=str(item.get("published_at", "未知")),
                        quote=str(item.get("quote", "")),
                        matched_reason="local_cache",
                    )
                )
                self.stats["cache_hits"] += 1
                if len(hits) >= 3:
                    break
        return hits

    def _retrieve_live(self, claim: AtomicClaim) -> List[OfficialEvidence]:
        if not self.live_search_enabled:
            return []
        query = f"{claim.topic} {claim.entity} {claim.location} {claim.time_scope}"
        self.stats["http_queries"] += 1
        self._log("官方检索(HTTP) query=%s", query)
        try:
            resp = requests.get(self.live_search_endpoint, params={"q": query}, timeout=self.cfg.REQUEST_TIMEOUT)
            resp.raise_for_status()
            payload = resp.json()
        except Exception:
            return []

        items = payload if isinstance(payload, list) else payload.get("items", [])
        results: List[OfficialEvidence] = []
        for item in items:
            url = str(item.get("url", ""))
            if not url:
                continue
            ok, publisher, tier = self._is_whitelisted(url)
            if not ok:
                continue
            results.append(
                OfficialEvidence(
                    source_tier=tier,
                    publisher=publisher,
                    title=str(item.get("title", "")),
                    url=url,
                    published_at=str(item.get("published_at", "未知")),
                    quote=str(item.get("snippet", "")),
                    matched_reason="live_search",
                )
            )
            self.stats["http_items"] += 1
            self.stats["whitelist_pass"] += 1
            if len(results) >= 3:
                break
        self._log("官方检索(HTTP) 命中=%s", len(results))
        return results

    def _retrieve_live_mcp(self, claim: AtomicClaim) -> List[OfficialEvidence]:
        if not self.mcp_search_client or not self.mcp_search_client.enabled:
            return []
        query = (claim.claim_text or "").strip() if claim.source_file == "topic_prefetch" else ""
        if not query:
            query = f"{claim.topic} {claim.entity} {claim.location} {claim.time_scope}"
        self.stats["mcp_queries"] += 1
        self._log("官方检索(MCP) query=%s", query)
        items = self.mcp_search_client.search(query=query, limit=5)
        results: List[OfficialEvidence] = []
        for item in items:
            ok, publisher, tier = self._is_whitelisted(item.url)
            if not ok:
                continue
            results.append(
                OfficialEvidence(
                    source_tier=tier,
                    publisher=publisher,
                    title=item.title,
                    url=item.url,
                    published_at=item.published_at or "未知",
                    quote=item.snippet,
                    matched_reason="mcp_search",
                )
            )
            self.stats["mcp_items"] += 1
            self.stats["whitelist_pass"] += 1
            if len(results) >= 3:
                break
        self._log("官方检索(MCP) 原始=%s 白名单命中=%s", len(items), len(results))
        return results

    def retrieve_topic_official(self, topic: str, date_hint: str = "") -> List[OfficialEvidence]:
        query_map = {
            "航班": [
                f"UAE flight status GCAA Etihad Emirates airport reopening {date_hint}",
                f"Dubai Abu Dhabi airport operations official notice NOTAM {date_hint}",
                f"阿联酋 迪拜 阿布扎比 航班 放行 机场 通知 {date_hint}",
                f"阿联酋 民航局 航班 取消 改签 通告 {date_hint}",
            ],
            "住宿": [
                f"UAE stranded passenger hotel accommodation policy official DCT DET {date_hint}",
                f"Abu Dhabi DCT Dubai DET hotel extension policy same terms {date_hint}",
                f"阿联酋 滞留 旅客 酒店 免费 续住 政策 {date_hint}",
                f"阿布扎比 DCT 迪拜 DET 酒店 续住 通知 {date_hint}",
            ],
            "路线": [
                f"UAE Oman border status official notice crossing visa update {date_hint}",
                f"UAE evacuation route Oman latest official transport advisory {date_hint}",
                f"阿联酋 阿曼 边境 通关 路线 通知 {date_hint}",
                f"迪拜 阿布扎比 阿曼 撤离 路线 最新 {date_hint}",
            ],
            "安全": [
                f"UAE security advisory official statement MOFA UAE {date_hint}",
                f"Abu Dhabi Dubai safety alert official civil defence {date_hint}",
                f"阿联酋 安全 风险 警报 官方 通告 {date_hint}",
                f"迪拜 阿布扎比 安全 提示 官方 消息 {date_hint}",
            ],
        }
        queries = [q.strip() for q in query_map.get(topic, []) if q.strip()]
        merged: List[OfficialEvidence] = []
        seen = set()
        for q in queries:
            self.stats["topic_prefetch_queries"] += 1
            fake_claim = AtomicClaim(
                claim_id=f"topic-{topic}-{q}",
                topic=topic,
                claim_text=q,
                entity="官方",
                location="UAE",
                time_scope=date_hint or "近期",
                polarity="uncertain",
                source_type="official",
                source_file="topic_prefetch",
            )
            hits = self._retrieve_live_mcp(fake_claim)
            if len(hits) < 2:
                hits = self._retrieve_live(fake_claim)
            for e in hits:
                k = (e.publisher, e.title, e.url)
                if k in seen:
                    continue
                seen.add(k)
                merged.append(e)
                if len(merged) >= 4:
                    break
            if len(merged) >= 4:
                break
        self._log("官方先行预抓 topic=%s 命中=%s", topic, len(merged))
        return merged[:4]

    def retrieve_for_claim(self, claim: AtomicClaim) -> List[OfficialEvidence]:
        results = self._retrieve_from_local_cache(claim)
        if len(results) < 2:
            live = self._retrieve_live_mcp(claim)
            if len(live) < 2:
                live = self._retrieve_live(claim)
            seen = {(x.publisher, x.title, x.url) for x in results}
            for item in live:
                key = (item.publisher, item.title, item.url)
                if key in seen:
                    continue
                seen.add(key)
                results.append(item)
        return results[:3]

    def get_stats(self) -> Dict[str, int]:
        return dict(self.stats)
