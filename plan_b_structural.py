from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class PlanBDecision:
    triggered: bool
    symbol: str
    side: str
    moneyness_bucket: str
    stop_loss_pts: float
    target_pts: float
    profit_lock_trigger_pts: float
    profit_lock_exit_pts: float
    volume_ratio: float
    reason: str


PLAN_B_MIN_SL_PTS: float = 15.0
PLAN_B_MIN_TARGET_PTS: float = 30.0
PLAN_B_LOCK_TRIGGER_LOW_PTS: float = 20.0
PLAN_B_LOCK_TRIGGER_HIGH_PTS: float = 25.0
PLAN_B_LOCK_EXIT_PTS: float = 20.0
PLAN_B_MIN_VOLUME: float = 1.0
PLAN_B_LOOKBACK_DAYS: int = 30
PLAN_B_TIMEFRAMES: Tuple[str, ...] = ("1W", "1D", "2H", "1H", "15m", "5m", "3m")


def evaluate_plan_b_structural(proposal: Dict[str, Any]) -> PlanBDecision:
    symbol = str(proposal.get("symbol") or "").upper()
    spot = float(proposal.get("spot") or 0.0)
    vol = float(
        proposal.get("volume_ratio")
        if proposal.get("volume_ratio") is not None
        else (proposal.get("volume") or 0.0)
    )

    if vol <= PLAN_B_MIN_VOLUME:
        return PlanBDecision(
            triggered=False,
            symbol=symbol,
            side=str(proposal.get("side") or "CE").upper(),
            moneyness_bucket="ATM",
            stop_loss_pts=PLAN_B_MIN_SL_PTS,
            target_pts=PLAN_B_MIN_TARGET_PTS,
            profit_lock_trigger_pts=PLAN_B_LOCK_TRIGGER_LOW_PTS,
            profit_lock_exit_pts=PLAN_B_LOCK_EXIT_PTS,
            volume_ratio=vol,
            reason=f"PLAN_B_LOW_VOLUME({vol:.2f}<=1.0)",
        )

    pdh = proposal.get("pdh")
    pdl = proposal.get("pdl")
    pwh = proposal.get("pwh")
    pwl = proposal.get("pwl")
    liq_low = proposal.get("liquidity_low") or proposal.get("eq_lows")
    res_tl = proposal.get("resistance_trendline")
    sup_tl = proposal.get("support_trendline")
    reversal_hint = str(proposal.get("plan_b_signal") or "").upper()

    side: Optional[str] = None
    reason_parts: List[str] = [f"VOL={vol:.2f}>1.0"]

    if reversal_hint in ("CE", "BULL", "BREAKOUT_CE", "SWEEP_REVERSAL_CE"):
        side = "CE"
        reason_parts.append(f"SIG={reversal_hint}")
    elif reversal_hint in ("PE", "BEAR", "BREAKDOWN_PE", "SWEEP_REVERSAL_PE"):
        side = "PE"
        reason_parts.append(f"SIG={reversal_hint}")

    if side is None and spot > 0.0:
        if pdh is not None and spot > float(pdh):
            side = "CE"
            reason_parts.append("BREAK_ABOVE_PDH_CE")
        elif res_tl is not None and spot > float(res_tl):
            side = "CE"
            reason_parts.append("BREAK_RES_TRENDLINE_CE")
        elif pwh is not None and spot > float(pwh):
            side = "CE"
            reason_parts.append("BREAK_PWH_CE")
        elif pdl is not None and spot < float(pdl):
            side = "PE"
            reason_parts.append("BREAK_BELOW_PDL_PE")
        elif sup_tl is not None and spot < float(sup_tl):
            side = "PE"
            reason_parts.append("BREAK_SUP_TRENDLINE_PE")
        elif pwl is not None and spot < float(pwl):
            side = "PE"
            reason_parts.append("BREAK_PWL_PE")
        elif liq_low is not None and abs(spot - float(liq_low)) / max(spot, 1e-6) <= 0.0025:
            side = "CE"
            reason_parts.append("LIQ_LOW_SWEEP_REVERSAL_CE")

    if side is None:
        return PlanBDecision(
            triggered=False,
            symbol=symbol,
            side=str(proposal.get("side") or "CE").upper(),
            moneyness_bucket="ATM",
            stop_loss_pts=PLAN_B_MIN_SL_PTS,
            target_pts=PLAN_B_MIN_TARGET_PTS,
            profit_lock_trigger_pts=PLAN_B_LOCK_TRIGGER_LOW_PTS,
            profit_lock_exit_pts=PLAN_B_LOCK_EXIT_PTS,
            volume_ratio=vol,
            reason="PLAN_B_NO_STRUCTURAL_TRIGGER",
        )

    moneyness = str(proposal.get("moneyness_bucket") or "ATM").upper()
    if moneyness not in ("ATM", "SLIGHT_ITM", "ITM", "SLIGHT_ATM", "SLIGHT_OTM", "OTM"):
        moneyness = "ATM"

    return PlanBDecision(
        triggered=True,
        symbol=symbol,
        side=side,
        moneyness_bucket=moneyness,
        stop_loss_pts=PLAN_B_MIN_SL_PTS,
        target_pts=PLAN_B_MIN_TARGET_PTS,
        profit_lock_trigger_pts=PLAN_B_LOCK_TRIGGER_LOW_PTS,
        profit_lock_exit_pts=PLAN_B_LOCK_EXIT_PTS,
        volume_ratio=vol,
        reason="PLAN_B|" + "|".join(reason_parts),
    )


def check_plan_b_exit(entry_ltp: float, peak_ltp: float, current_ltp: float) -> Tuple[bool, str]:
    pnl_pts = current_ltp - entry_ltp
    peak_pts = peak_ltp - entry_ltp

    if pnl_pts <= -PLAN_B_MIN_SL_PTS:
        return True, f"PLAN_B_SL({pnl_pts:+.1f}pts)"
    if pnl_pts >= PLAN_B_MIN_TARGET_PTS:
        return True, f"PLAN_B_TARGET({pnl_pts:+.1f}pts)"
    if peak_pts >= PLAN_B_LOCK_TRIGGER_LOW_PTS and pnl_pts <= PLAN_B_LOCK_EXIT_PTS:
        return True, f"PLAN_B_LOCK_20({pnl_pts:+.1f}pts,peak={peak_pts:+.1f})"
    return False, ""
