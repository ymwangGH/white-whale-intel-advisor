"""
地缘政治硬指标采集模块。

- Brent 原油价格异常检测（Yahoo Finance API，免费无 Key）
  原油价格是中东冲突烈度的代理指标，大幅波动往往预示局势变化。

- ILS（以色列谢克尔）汇率异常检测（open.er-api.com，免费无 Key）
  ILS 是以色列局势风险的市场反应指标，贬值反映地区风险情绪升温。

所有采集失败时返回空列表，不抛出异常。
"""

import hashlib
import logging
from datetime import datetime, timezone
from typing import List, Optional

import requests

from situation_monitor.config import SituationConfig
from situation_monitor.models import SituationSignal

# Yahoo Finance API（Brent 原油期货）
_BRENT_URL = "https://query1.finance.yahoo.com/v8/finance/chart/BZ%3DF"
# 免费汇率 API
_FOREX_URL = "https://open.er-api.com/v6/latest/USD"

# Brent 原油正常区间（USD/桶）
# 中东局势平稳时约 70-90；突破 95+ 或跌破 65 视为异常
_BRENT_LOW = 65.0
_BRENT_HIGH = 95.0

# ILS 汇率正常区间（1 USD = N ILS）
# 平时约 3.6-3.9；超出区间反映风险情绪变化
_ILS_LOW = 3.4
_ILS_HIGH = 4.2


def _make_signal_id(key: str) -> str:
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:16]


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_brent_signal(
    cfg: SituationConfig,
    logger: Optional[logging.Logger] = None,
) -> List[SituationSignal]:
    """通过 Yahoo Finance 获取 Brent 原油价格，检测地缘风险异常。"""
    import time
    log = logger or logging.getLogger(__name__)
    t0 = time.time()
    log.info("[硬指标] 开始采集 Brent 原油价格（Yahoo Finance）")
    signals: List[SituationSignal] = []

    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; SituationMonitor/1.0)"}
        resp = requests.get(
            _BRENT_URL,
            params={"interval": "1d", "range": "2d"},
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        meta = data["chart"]["result"][0]["meta"]
        price = float(meta.get("regularMarketPrice") or meta.get("previousClose") or 0)
        prev_close = float(meta.get("previousClose") or price)
        elapsed = time.time() - t0
        log.info(
            "[硬指标] Brent 原油 | 价格=%.2f USD/桶 | 昨收=%.2f | 耗时=%.1fs",
            price, prev_close, elapsed
        )
    except Exception as exc:
        log.warning("[硬指标] Brent 原油采集失败 | 耗时=%.1fs | 错误: %s", time.time() - t0, exc)
        return []

    if price <= 0:
        log.warning("[硬指标] Brent 原油价格无效: %s", price)
        return []

    change_pct = ((price - prev_close) / prev_close * 100) if prev_close else 0
    is_abnormal = price < _BRENT_LOW or price > _BRENT_HIGH or abs(change_pct) >= 4.0

    if not is_abnormal:
        log.info(
            "[硬指标] Brent 原油正常 ✓ %.2f USD（区间 [%.1f, %.1f]，日涨跌 %.2f%%）",
            price, _BRENT_LOW, _BRENT_HIGH, change_pct
        )
        return []

    # 判断异常含义
    if price > _BRENT_HIGH or change_pct >= 4.0:
        direction = "大幅上涨"
        implication = "可能反映市场对中东冲突升级的担忧，供给中断风险上升"
        intensity_score = 2
    elif abs(change_pct) >= 4.0 and change_pct < 0:
        direction = "大幅下跌"
        implication = "可能反映停火/降级预期或全球需求担忧"
        intensity_score = 1
    else:
        direction = "偏低"
        implication = "可能反映冲突缓和或经济衰退预期"
        intensity_score = 1

    content = (
        f"Brent 原油硬指标：当前价格 {price:.2f} USD/桶，"
        f"昨日收盘 {prev_close:.2f}，日涨跌幅 {change_pct:+.2f}%。"
        f"价格{direction}，{implication}。"
        f"正常参考区间：[{_BRENT_LOW}, {_BRENT_HIGH}] USD/桶。"
    )
    log.warning("[硬指标] Brent 原油异常 ▶ %.2f USD（%s，日变化 %+.2f%%）", price, direction, change_pct)

    signals.append(
        SituationSignal(
            signal_id=_make_signal_id(f"brent-{price:.2f}-{_now_utc()[:10]}"),
            title=f"Brent 原油硬指标异常：{price:.2f} USD/桶（{direction}）",
            url="https://finance.yahoo.com/quote/BZ%3DF/",
            content=content,
            published_at=_now_utc(),
            source_tier="T2",
            signal_type="hard_indicator",
            trust_level="confirmed",
            source_name="Yahoo Finance / Brent Crude",
            intensity_score=intensity_score,
        )
    )
    return signals


def fetch_ils_signal(
    cfg: SituationConfig,
    logger: Optional[logging.Logger] = None,
) -> List[SituationSignal]:
    """检测 ILS（以色列谢克尔）汇率异常，作为以色列局势风险代理指标。"""
    import time
    log = logger or logging.getLogger(__name__)
    t0 = time.time()
    log.info("[硬指标] 开始采集 ILS 汇率（open.er-api.com）")
    signals: List[SituationSignal] = []

    try:
        resp = requests.get(_FOREX_URL, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        rate = data.get("rates", {}).get("ILS")
        elapsed = time.time() - t0
        if rate is None:
            log.warning("[硬指标] ILS 汇率无数据 | 耗时=%.1fs", elapsed)
            return []
        rate = float(rate)
        log.info("[硬指标] ILS 汇率 | 1 USD = %.4f ILS | 耗时=%.1fs", rate, elapsed)
    except Exception as exc:
        log.warning("[硬指标] ILS 汇率采集失败 | 耗时=%.1fs | 错误: %s", time.time() - t0, exc)
        return []

    if _ILS_LOW <= rate <= _ILS_HIGH:
        log.info("[硬指标] ILS 汇率正常 ✓ %.4f（区间 [%.2f, %.2f]）", rate, _ILS_LOW, _ILS_HIGH)
        return []

    if rate > _ILS_HIGH:
        direction = "异常偏弱（谢克尔贬值）"
        implication = "反映市场对以色列地区安全形势的担忧，资金流出压力"
    else:
        direction = "异常偏强（谢克尔升值）"
        implication = "可能反映局势缓和或停火预期"

    content = (
        f"ILS 硬指标异常：1 USD = {rate:.4f} ILS（以色列谢克尔{direction}），"
        f"正常区间 [{_ILS_LOW}, {_ILS_HIGH}]。{implication}。"
    )
    log.warning("[硬指标] ILS 汇率异常 ▶ %.4f（%s）", rate, direction)

    signals.append(
        SituationSignal(
            signal_id=_make_signal_id(f"ils-{rate:.4f}-{_now_utc()[:10]}"),
            title=f"ILS 汇率硬指标异常：1 USD = {rate:.4f} ILS（{direction}）",
            url="https://www.exchangerate-api.com",
            content=content,
            published_at=_now_utc(),
            source_tier="T2",
            signal_type="hard_indicator",
            trust_level="confirmed",
            source_name="open.er-api.com / ILS",
        )
    )
    return signals


def collect_hard_indicators(
    cfg: SituationConfig,
    logger: Optional[logging.Logger] = None,
) -> List[SituationSignal]:
    """汇总所有地缘政治硬指标信号。"""
    log = logger or logging.getLogger(__name__)
    signals: List[SituationSignal] = []
    signals.extend(fetch_brent_signal(cfg, log))
    signals.extend(fetch_ils_signal(cfg, log))
    log.info("[硬指标] 采集完成，共 %d 条异常信号", len(signals))
    return signals


__all__ = ["collect_hard_indicators"]
