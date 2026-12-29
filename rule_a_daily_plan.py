from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Tuple


@dataclass(frozen=True)
class IndexPlan:
    symbol: str
    base_trail_pct: float
    min_adx: float = 0.0


RULE_A_INDEX_PLAN: Dict[str, IndexPlan] = {
    "NIFTY": IndexPlan(symbol="NIFTY", base_trail_pct=1.5, min_adx=0.0),
    "BANKNIFTY": IndexPlan(symbol="BANKNIFTY", base_trail_pct=2.0, min_adx=0.0),
    "MIDCPNIFTY": IndexPlan(symbol="MIDCPNIFTY", base_trail_pct=1.5, min_adx=0.0),
    "SENSEX": IndexPlan(symbol="SENSEX", base_trail_pct=1.8, min_adx=0.0),
}


def get_rule_a_window(now_ist: datetime) -> Tuple[str, bool, bool]:
    hhmm = (now_ist.hour, now_ist.minute)
    if (9, 15) <= hhmm < (9, 45):
        return "OPENING_VOL", True, False
    if (9, 45) <= hhmm < (11, 30):
        return "MORNING_TREND", True, True
    if (11, 30) <= hhmm < (13, 30):
        return "MIDDAY_CHOP", True, False
    if (13, 30) <= hhmm < (15, 15):
        return "POWER_HOUR", True, True
    return "CLOSED", False, False


def evaluate_option_a1_scan(proposal: Dict[str, Any]) -> Tuple[bool, str, str]:
    symbol = str(proposal.get("symbol") or "").upper()
    plan = RULE_A_INDEX_PLAN.get(symbol)
    if not plan:
        return False, "CE", "UNKNOWN_SYMBOL"
    side = str(proposal.get("side") or "CE").upper()
    st_dir = str(proposal.get("supertrend_dir") or "").upper()
    if st_dir == "BULL":
        return True, "CE", "RULE_A1_BULL_SUPERTREND"
    if st_dir == "BEAR":
        return True, "PE", "RULE_A1_BEAR_SUPERTREND"
    return True, side, "RULE_A1_NEUTRAL_FALLBACK"
