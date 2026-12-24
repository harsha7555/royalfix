from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from option_c_sudden_news import evaluate_option_c_sudden_news
from plan_b_structural import evaluate_plan_b_structural
from rule_a_daily_plan import evaluate_option_a1_scan


@dataclass
class StrategyChoice:
    approved: bool
    plan_name: str
    side: str
    moneyness_bucket: str
    long_run: bool
    use_plan_b_exits: bool
    reason: str


def auto_select_strategy(
    proposal: Dict[str, Any],
    now_ts: Optional[float] = None,
    rule_a_long_run: bool = False,
    long_run_trail_pct: float = 3.5,
) -> StrategyChoice:
    # Priority 1: Plan C (shock / continuous FII dumping)
    c_dec = evaluate_option_c_sudden_news(
        proposal=proposal,
        now_ts=now_ts,
        long_run_trail_pct=long_run_trail_pct,
    )
    if c_dec.triggered:
        return StrategyChoice(
            approved=True,
            plan_name="PLAN_C_SHOCK",
            side=c_dec.side,
            moneyness_bucket=c_dec.moneyness_bucket,
            long_run=True,
            use_plan_b_exits=False,
            reason=c_dec.reason,
        )

    # Priority 2: Plan B (30-day structural levels with volume > 1.0)
    b_dec = evaluate_plan_b_structural(proposal)
    if b_dec.triggered:
        return StrategyChoice(
            approved=True,
            plan_name="PLAN_B_STRUCTURAL",
            side=b_dec.side,
            moneyness_bucket=b_dec.moneyness_bucket,
            long_run=False,
            use_plan_b_exits=True,
            reason=b_dec.reason,
        )

    # Priority 3: Option A + A.1 daily plan
    ok, side, reason = evaluate_option_a1_scan(proposal)
    if ok:
        return StrategyChoice(
            approved=True,
            plan_name="OPTION_A_A1",
            side=side,
            moneyness_bucket=str(proposal.get("moneyness_bucket") or "ATM").upper(),
            long_run=rule_a_long_run,
            use_plan_b_exits=False,
            reason=reason,
        )

    return StrategyChoice(
        approved=False,
        plan_name="NONE",
        side=side,
        moneyness_bucket="ATM",
        long_run=False,
        use_plan_b_exits=False,
        reason=reason,
    )
