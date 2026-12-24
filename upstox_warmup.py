from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

logger = logging.getLogger("ROYAL_UPSTOX_WARMUP")

UPSTOX_V3_HISTORICAL_BASE = "https://api.upstox.com/v3/historical-candle"


def fetch_v3_candles(
    underlier_key: str,
    unit: str,
    interval: str,
    to_date: str,
    from_date: str,
    token: str,
    timeout: int = 10,
) -> List[List[Any]]:
    if not token or not underlier_key:
        return []
    encoded_key = quote(underlier_key, safe="")
    url = f"{UPSTOX_V3_HISTORICAL_BASE}/{encoded_key}/{unit}/{interval}/{to_date}/{from_date}"
    try:
        resp = requests.get(
            url,
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            logger.warning("V3 historical HTTP %s for %s %s/%s", resp.status_code, underlier_key, unit, interval)
            return []
        candles = ((resp.json() or {}).get("data") or {}).get("candles") or []
        return candles if isinstance(candles, list) else []
    except Exception as exc:
        logger.warning("V3 historical failed (%s): %s", type(exc).__name__, exc)
        return []


def _trend_from_candles(candles: List[List[Any]]) -> str:
    if len(candles) < 3:
        return "NEUTRAL"
    # Upstox candles: [timestamp, open, high, low, close, volume, oi]
    recent = float(candles[0][4])
    older = float(candles[min(len(candles) - 1, 5)][4])
    if recent > older * 1.001:
        return "BULL"
    if recent < older * 0.999:
        return "BEAR"
    return "NEUTRAL"


def _simple_adx_proxy(candles: List[List[Any]]) -> float:
    if len(candles) < 5:
        return 0.0
    ranges = [abs(float(c[2]) - float(c[3])) for c in candles[:10]]
    avg_rng = sum(ranges) / max(len(ranges), 1)
    close = max(float(candles[0][4]), 1.0)
    return round(min(60.0, (avg_rng / close) * 2000.0), 2)


def run_premarket_multitf_warmup(symbol: str, underlier_key: str, token: str) -> Dict[str, Any]:
    """
    Fetches multi-timeframe Upstox V3 candles (1d, 1w, 15m) to compute PDH/PDL, PWH/PWL,
    volume_ratio, tf_trends, adx_10, and supertrend_dir.
    """
    today = date.today()
    to_str = today.strftime("%Y-%m-%d")
    from_30d = (today - timedelta(days=35)).strftime("%Y-%m-%d")
    from_7d = (today - timedelta(days=7)).strftime("%Y-%m-%d")

    daily = fetch_v3_candles(underlier_key, "days", "1", to_str, from_30d, token)
    weekly = fetch_v3_candles(underlier_key, "weeks", "1", to_str, (today - timedelta(days=90)).strftime("%Y-%m-%d"), token)
    m15 = fetch_v3_candles(underlier_key, "minutes", "15", to_str, from_7d, token)

    pdh: Optional[float] = None
    pdl: Optional[float] = None
    pwh: Optional[float] = None
    pwl: Optional[float] = None
    liquidity_low: Optional[float] = None
    spot: float = 0.0
    volume_ratio: float = 1.0

    if daily:
        spot = float(daily[0][4])
        ref = daily[1] if len(daily) > 1 else daily[0]
        pdh = float(ref[2])
        pdl = float(ref[3])
        lows = [float(c[3]) for c in daily[:20]]
        liquidity_low = min(lows) if lows else pdl
        vols = [float(c[5]) for c in daily[:10] if len(c) > 5]
        if len(vols) >= 2 and (sum(vols[1:]) / max(len(vols) - 1, 1)) > 0:
            volume_ratio = round(vols[0] / (sum(vols[1:]) / (len(vols) - 1)), 2)

    if weekly:
        wref = weekly[1] if len(weekly) > 1 else weekly[0]
        pwh = float(wref[2])
        pwl = float(wref[3])

    daily_trend = _trend_from_candles(daily)
    m15_trend = _trend_from_candles(m15)
    tf_trends = {
        "1d": daily_trend,
        "1w": _trend_from_candles(weekly),
        "15m": m15_trend,
    }
    supertrend_dir = "BULL" if m15_trend == "BULL" else ("BEAR" if m15_trend == "BEAR" else daily_trend)

    return {
        "symbol": symbol,
        "underlier_key": underlier_key,
        "ok": bool(daily or m15 or weekly),
        "spot": spot,
        "pdh": pdh,
        "pdl": pdl,
        "pwh": pwh,
        "pwl": pwl,
        "liquidity_low": liquidity_low,
        "volume_ratio": volume_ratio,
        "tf_trends": tf_trends,
        "adx_10": _simple_adx_proxy(m15 or daily),
        "supertrend_dir": supertrend_dir,
    }
