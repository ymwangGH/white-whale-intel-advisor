"""
Trump Truth Social 采集客户端。

采集策略（双路，主路失败自动降级）：
  主路：RSS 接口 GET https://truthsocial.com/@realDonaldTrump.rss
        — Truth Social 站点部署了 Cloudflare Bot Protection，
          纯 HTTP 请求可能收到 403 challenge，此时自动切换降级路径。
  降级：Grok web_search 搜索 Trump Truth Social 中东相关内容
        — 需要配置 GROK_API_KEY，通过 GrokClient 实例传入。

信源等级：T1（国家元首直接表态），signal_type = "leader_statement"。
"""

import hashlib
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Optional
from email.utils import parsedate_to_datetime

import requests

from situation_monitor.models import SituationSignal

if TYPE_CHECKING:
    from situation_monitor.grok_client import GrokClient

_TRUTH_SOCIAL_RSS = "https://truthsocial.com/@realDonaldTrump.rss"

_MIDDLE_EAST_KEYWORDS = [
    "iran", "israel", "middle east", "ceasefire", "strike", "nuclear",
    "hamas", "hezbollah", "gaza", "tehran", "jerusalem", "netanyahu",
    "khamenei", "saudi", "gulf", "idf", "sanction", "hostage",
    "deal", "war", "peace", "bomb", "attack", "missile",
]


def _make_signal_id(title: str, url: str) -> str:
    return hashlib.md5(f"truth|{title}|{url}".encode("utf-8")).hexdigest()[:16]


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_pub_date(pub_date_str: str) -> str:
    """将 RSS pubDate（RFC 2822）转换为 ISO 8601 UTC 字符串。"""
    if not pub_date_str:
        return _now_utc()
    try:
        dt = parsedate_to_datetime(pub_date_str)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return _now_utc()


def _is_middle_east_relevant(text: str) -> bool:
    lower = text.lower()
    return any(kw in lower for kw in _MIDDLE_EAST_KEYWORDS)


def _fetch_via_rss(
    max_items: int,
    logger: logging.Logger,
    timeout: int,
) -> List[SituationSignal]:
    """主路：直接拉取 Truth Social RSS。受 Cloudflare Bot Protection 限制，可能返回空列表。"""
    import time
    t0 = time.time()
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        resp = requests.get(_TRUTH_SOCIAL_RSS, timeout=timeout, headers=headers)
    except Exception as exc:
        logger.warning("[TruthSocial-RSS] 网络请求失败 | 耗时=%.1fs | %s", time.time() - t0, exc)
        return []

    if resp.status_code != 200:
        cf_mitigated = resp.headers.get("cf-mitigated", "")
        if cf_mitigated:
            logger.warning(
                "[TruthSocial-RSS] Cloudflare Bot Protection 拦截 (HTTP %d, cf-mitigated=%s)"
                " — 将切换到 Grok 降级路径",
                resp.status_code, cf_mitigated,
            )
        else:
            logger.warning("[TruthSocial-RSS] HTTP %d，跳过", resp.status_code)
        return []

    logger.info(
        "[TruthSocial-RSS] 响应成功 | HTTP=200 | 耗时=%.1fs | 大小=%d bytes",
        time.time() - t0, len(resp.content),
    )
    try:
        root = ET.fromstring(resp.text)
    except ET.ParseError as exc:
        logger.warning("[TruthSocial-RSS] XML 解析失败: %s", exc)
        return []

    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}
    items = root.findall(".//item")
    logger.info("[TruthSocial-RSS] RSS 共 %d 条帖子，开始过滤中东相关内容", len(items))

    signals: List[SituationSignal] = []
    for item in items[:max_items]:
        title_el = item.find("title")
        link_el = item.find("link")
        pub_date_el = item.find("pubDate")
        desc_el = item.find("description")
        content_el = item.find("content:encoded", ns)

        title = (title_el.text or "").strip() if title_el is not None else ""
        url = (link_el.text or "").strip() if link_el is not None else ""
        pub_date = (pub_date_el.text or "").strip() if pub_date_el is not None else ""
        description = (desc_el.text or "").strip() if desc_el is not None else ""
        full_content = (
            (content_el.text or description or "").strip()
            if content_el is not None
            else description
        )

        combined_text = f"{title} {description} {full_content}"
        if not _is_middle_east_relevant(combined_text):
            continue

        published_at = _parse_pub_date(pub_date)
        sid = _make_signal_id(title or full_content[:80], url)
        signals.append(
            SituationSignal(
                signal_id=sid,
                title=title or f"Trump Truth Social [{published_at[:10]}]",
                url=url,
                content=full_content[:800] or description[:800],
                published_at=published_at,
                source_tier="TruthSocial-T1",
                signal_type="leader_statement",
                trust_level="confirmed",
                source_name="Trump / Truth Social",
                actor_name="Donald Trump",
                actor_country="US",
                platform="Truth Social",
            )
        )

    logger.info("[TruthSocial-RSS] 过滤完成 | 原始=%d | 中东相关=%d 条", len(items), len(signals))
    return signals


def _fetch_via_grok(
    grok_client: "GrokClient",
    logger: logging.Logger,
) -> List[SituationSignal]:
    """
    降级路径：使用 Grok web_search 搜索 Trump Truth Social 中东相关帖子。
    当 RSS 被 Cloudflare 拦截时自动启用。
    """
    import time
    logger.info("[TruthSocial-Grok] 启动 Grok 降级采集（RSS 不可用）")
    queries = [
        "Trump Truth Social post Iran Israel Middle East ceasefire",
        'site:truthsocial.com "realDonaldTrump" Iran Israel 2026',
    ]
    all_signals: List[SituationSignal] = []
    for q in queries:
        t0 = time.time()
        sigs = grok_client.search_web(q)
        logger.info(
            "[TruthSocial-Grok] 查询完成 | 耗时=%.1fs | 返回=%d 条 | query=%s",
            time.time() - t0, len(sigs), q[:60],
        )
        # 强制设置信源元数据
        for s in sigs:
            if not s.actor_name:
                s.actor_name = "Donald Trump"
            s.actor_country = "US"
            s.platform = "Truth Social (via Grok)"
            s.signal_type = "leader_statement"
        all_signals.extend(sigs)
    logger.info("[TruthSocial-Grok] 降级采集完成，共 %d 条信号", len(all_signals))
    return all_signals


def fetch_trump_truth_social(
    max_items: int = 20,
    logger: Optional[logging.Logger] = None,
    timeout: int = 20,
    grok_client: Optional["GrokClient"] = None,
) -> List[SituationSignal]:
    """
    采集 Trump Truth Social 中东相关表态，双路自动降级：
      1. 优先尝试 RSS（无需 Key，速度快）
      2. RSS 被 Cloudflare 拦截时，降级到 Grok web_search（需 GROK_API_KEY）

    Args:
        max_items:    RSS 模式下最多处理的帖子数
        logger:       日志对象
        timeout:      RSS 请求超时秒数
        grok_client:  GrokClient 实例（RSS 失败时使用）
    """
    log = logger or logging.getLogger(__name__)

    # 主路：RSS
    signals = _fetch_via_rss(max_items, log, timeout)
    if signals:
        return signals

    # 降级：Grok web_search
    if grok_client is not None:
        return _fetch_via_grok(grok_client, log)

    log.warning(
        "[TruthSocial] RSS 不可用且未提供 GrokClient，无法采集 Trump 表态。"
        " 请配置 GROK_API_KEY 以启用 Grok 降级路径。"
    )
    return []


__all__ = ["fetch_trump_truth_social"]
