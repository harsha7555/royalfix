from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class OptionCDecision:
    triggered: bool
    sentiment: str
    side: str
    moneyness_bucket: str
    long_run: bool
    trail_pct: float
    reason: str


def evaluate_option_c_sudden_news(
    proposal: Dict[str, Any],
    now_ts: Optional[float] = None,
    max_shock_age_sec: int = 180,
    min_shock_conv: float = 65.0,
    long_run_trail_pct: float = 3.5,
) -> OptionCDecision:
    ts_now = time.time() if now_ts is None else now_ts
    sentiment = str(proposal.get("news_sentiment") or "NEUTRAL").upper()
    is_sudden = bool(proposal.get("sudden_news", False) or proposal.get("shock_event", False))
    fii_dumping = bool(proposal.get("fii_dumping", False))
    fii_streak = int(proposal.get("fii_consecutive_dump_days") or 0)
    continuous_fii_dump = bool(fii_dumping or fii_streak >= 2)

    conv = float(proposal.get("conv", 0.0))
    prop_ts = proposal.get("timestamp")
    age_ok = True if prop_ts is None else ((ts_now - float(prop_ts)) <= max_shock_age_sec)

    if continuous_fii_dump and age_ok:
        return OptionCDecision(
            triggered=True,
            sentiment="NEGATIVE",
            side="PE",
            moneyness_bucket="SLIGHT_OTM",
            long_run=True,
            trail_pct=long_run_trail_pct,
            reason=f"PLAN_C_CONTINUOUS_FII_DUMP_PE_SLIGHT_OTM(streak={fii_streak})",
        )

    if not (is_sudden and age_ok and conv >= min_shock_conv):
        return OptionCDecision(
            triggered=False,
            sentiment=sentiment,
            side=str(proposal.get("side") or "CE").upper(),
            moneyness_bucket=str(proposal.get("moneyness_bucket") or "ATM").upper(),
            long_run=False,
            trail_pct=1.5,
            reason="PLAN_C_STANDBY_NORMAL_DAY",
        )

    if sentiment == "NEGATIVE":
        return OptionCDecision(
            triggered=True,
            sentiment="NEGATIVE",
            side="PE",
            moneyness_bucket="SLIGHT_OTM",
            long_run=True,
            trail_pct=long_run_trail_pct,
            reason="PLAN_C_SUDDEN_NEG_NEWS_PE_SLIGHT_OTM",
        )

    if sentiment == "POSITIVE":
        requested_side = str(proposal.get("side") or "CE").upper()
        side = "CE" if requested_side in ("", "CE") else requested_side
        return OptionCDecision(
            triggered=True,
            sentiment="POSITIVE",
            side=side,
            moneyness_bucket=str(proposal.get("moneyness_bucket") or "SLIGHT_ITM").upper(),
            long_run=True,
            trail_pct=long_run_trail_pct,
            reason="PLAN_C_SUDDEN_POS_NEWS_GAP_UP_RUN",
        )

    return OptionCDecision(
        triggered=False,
        sentiment=sentiment,
        side=str(proposal.get("side") or "CE").upper(),
        moneyness_bucket=str(proposal.get("moneyness_bucket") or "ATM").upper(),
        long_run=False,
        trail_pct=1.5,
        reason="PLAN_C_NO_DIRECTIONAL_SHOCK",
    )
