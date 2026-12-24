from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List


def normalize_proposal(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalizes a producer proposal dict into the schema expected by bot.py."""
    symbol = str(raw.get("symbol") or "").upper().strip()
    side = str(raw.get("side") or "CE").upper().strip()
    if side not in ("CE", "PE"):
        side = "CE"
    vol = raw.get("volume_ratio") if raw.get("volume_ratio") is not None else raw.get("volume", 0.0)
    return {
        "symbol": symbol,
        "underlier_key": str(raw.get("underlier_key") or ""),
        "bot_role": str(raw.get("bot_role") or ""),
        "lot_size": int(raw.get("lot_size") or 1),
        "strike_step": int(raw.get("strike_step") or 50),
        "side": side,
        "conv": float(raw.get("conv") or 0.0),
        "ltp": float(raw.get("ltp") or 0.0),
        "spot": float(raw.get("spot") or 0.0),
        "iv": float(raw.get("iv") or 0.18),
        "volume": float(vol or 0.0),
        "volume_ratio": float(vol or 0.0),
        "moneyness_bucket": str(raw.get("moneyness_bucket") or "ATM").upper(),
        "news_sentiment": str(raw.get("news_sentiment") or "NEUTRAL").upper(),
        "sudden_news": bool(raw.get("sudden_news", False)),
        "shock_event": bool(raw.get("shock_event", raw.get("sudden_news", False))),
        "oi_bias": str(raw.get("oi_bias") or "NEUTRAL").upper(),
        "long_run": bool(raw.get("long_run", False)),
        "tf_trends": dict(raw.get("tf_trends") or {}),
        "adx_10": float(raw.get("adx_10") or 0.0),
        "supertrend_dir": str(raw.get("supertrend_dir") or "").upper(),
        "pdh": float(raw["pdh"]) if raw.get("pdh") is not None else None,
        "pdl": float(raw["pdl"]) if raw.get("pdl") is not None else None,
        "pwh": float(raw["pwh"]) if raw.get("pwh") is not None else None,
        "pwl": float(raw["pwl"]) if raw.get("pwl") is not None else None,
        "liquidity_low": float(raw["liquidity_low"]) if raw.get("liquidity_low") is not None else None,
        "resistance_trendline": float(raw["resistance_trendline"]) if raw.get("resistance_trendline") is not None else None,
        "support_trendline": float(raw["support_trendline"]) if raw.get("support_trendline") is not None else None,
        "plan_b_signal": str(raw.get("plan_b_signal") or "").upper(),
        "ohlc_snapshot": dict(raw.get("ohlc_snapshot") or {}),
        "timestamp": float(raw.get("timestamp") or time.time()),
        "source": str(raw.get("source") or f"UPSTOX_V3_{symbol}"),
    }


def merge_proposals(proposals: List[Dict[str, Any]], out_path: Path) -> List[Dict[str, Any]]:
    normalized = [normalize_proposal(p) for p in proposals if isinstance(p, dict) and p.get("symbol")]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(normalized, indent=2), encoding="utf-8")
    return normalized
