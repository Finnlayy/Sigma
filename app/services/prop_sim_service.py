"""
=========================================================
Datei:      app/services/prop_sim_service.py
Zweck:      Prop Firm Simulation Service — Sigma × LuxAlgo
            Wraps sigma.luxalgo.prop_tester (Python fallback
            or LuxAlgo's @luxalgo/prop-firm-sim-core via Node)
            and exposes it as /api/v1/prop-sim/*.
System:     Manas: Ciel Core Matrix — Projekt:Sigma × LuxAlgo
=========================================================
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from sigma.luxalgo.prop_tester import (
    SigmaPropSpec,
    TraderStats,
    monte_carlo_py,
    prop_sim_health,
    simulate_prop_challenge,
)

logger = logging.getLogger("app.services.prop_sim")


class PropSimService:
    def health(self) -> Dict[str, Any]:
        h = prop_sim_health()
        return {
            "service": "prop_firm_sim",
            "description": "Prop challenge Monte Carlo — LuxAlgo prop-firm-sim semantics + Sigma M8",
            **h,
        }

    def simulate(
        self,
        firm: str = "ftmo",
        challenge: str = "100k-2step",
        account_size: float = 100_000,
        max_loss_pct: float = 0.10,
        max_loss_mode: str = "static",
        daily_loss_pct: float = 0.05,
        profit_target_pct: float = 0.08,
        win_rate: float = 0.48,
        avg_win_r: float = 1.6,
        avg_loss_r: float = 1.0,
        trades_per_day: float = 4,
        risk_pct: float = 0.01,
        paths: int = 10_000,
        seed: int = 42,
    ) -> Dict[str, Any]:
        spec = SigmaPropSpec(
            firm=firm,
            challenge=challenge,
            account_size=account_size,
            max_loss_pct=max_loss_pct,
            max_loss_mode=max_loss_mode,
            daily_loss_pct=daily_loss_pct,
            profit_target_pct=profit_target_pct,
        )
        trader = TraderStats(win_rate=win_rate, avg_win_r=avg_win_r, avg_loss_r=avg_loss_r, trades_per_day=trades_per_day, risk_pct=risk_pct)
        return simulate_prop_challenge(spec, trader, paths=paths, seed=seed)

    def simulate_from_sigma_m8(self, m8_state: str = "ACTIVE", max_daily_loss_usd: float = 600, account_size: float = 10_000, win_rate: float = 0.48) -> Dict[str, Any]:
        spec = SigmaPropSpec.from_sigma_m8(m8_state=m8_state, max_daily_loss_usd=max_daily_loss_usd, account_size=account_size)
        trader = TraderStats(win_rate=win_rate)
        return simulate_prop_challenge(spec, trader)


_service = None


def get_prop_sim_service():
    global _service
    if _service is None:
        _service = PropSimService()
    return _service
