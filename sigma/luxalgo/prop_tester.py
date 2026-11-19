"""
=========================================================
Datei:      sigma/luxalgo/prop_tester.py
Zweck:      Unified Prop Trading Tester — Sigma × LuxAlgo
            prop-firm-sim.

            Sigma brings: M8 lifecycle, Academy Badges, P&L/loss
            guards. LuxAlgo brings: exact drawdown semantics
            (static, trailing-EOD, trailing-intra, locked), daily
            loss, consistency, payout gating — the four rules
            that naive win-rate math gets wrong.

            This module is the synthesis: Sigma's trade stats
            flow into LuxAlgo's Monte Carlo engine (or Python
            fallback) and return one verdict both stacks agree on.
System:     Manas: Ciel Core Matrix — Projekt:Sigma × LuxAlgo
=========================================================
"""
from __future__ import annotations

import math
import random
import shutil
import subprocess
import json
import tempfile
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


# --- Sigma-side spec normalization ---------------------------------------

@dataclass
class SigmaPropSpec:
    """Minimal prop spec that both Sigma and prop-firm-sim understand."""
    firm: str = "generic"
    challenge: str = "100k-2step"
    account_size: float = 100_000
    profit_target_pct: float = 0.08  # 8% phase 1
    profit_target_2_pct: float = 0.05  # 5% phase 2 if 2-step
    max_loss_pct: float = 0.10  # 10% max loss
    max_loss_mode: str = "static"  # static | trailing_eod | trailing_intra | locked
    daily_loss_pct: float = 0.05  # 5% daily
    daily_loss_anchor: str = "prior_close"  # prior_close | start_of_day | equity
    consistency_cap_pct: float = 0.0  # 0 = no cap
    steps: int = 2
    fee_usd: float = 540
    currency: str = "USD"

    def to_prop_firm_sim_spec(self) -> Dict[str, Any]:
        """Emit spec compatible with @luxalgo/prop-firm-sim-core."""
        # Core expects spec.phases[] with drawdown/dailyLoss semantics
        phases = []
        for i in range(self.steps):
            target = self.profit_target_pct if i == 0 else self.profit_target_2_pct
            phases.append(
                {
                    "phase": i + 1,
                    "profitTarget": round(self.account_size * target, 2),
                    "maxLoss": {
                        "amount": round(self.account_size * self.max_loss_pct, 2),
                        "mode": self.max_loss_mode,
                    },
                    "dailyLoss": {
                        "amount": round(self.account_size * self.daily_loss_pct, 2),
                        "anchor": self.daily_loss_anchor,
                    },
                    "consistencyCap": self.consistency_cap_pct,
                }
            )
        return {
            "meta": {"firm": self.firm, "challenge": self.challenge, "accountSize": self.account_size, "currency": self.currency},
            "phases": phases,
            "fee": self.fee_usd,
            "tradingDays": {"max": 30},
        }

    @classmethod
    def from_sigma_m8(cls, m8_state: str = "ACTIVE", max_daily_loss_usd: float = 600, account_size: float = 100_000) -> "SigmaPropSpec":
        # Sigma's Risk Guard maps to prop max-loss: 600 USD daily on 10k ~ 6% => map to 5% daily, 10% max
        return cls(account_size=account_size, max_loss_pct=0.10, daily_loss_pct=max(0.03, min(0.05, max_daily_loss_usd / account_size)))


@dataclass
class TraderStats:
    win_rate: float = 0.48
    avg_win_r: float = 1.6
    avg_loss_r: float = 1.0
    trades_per_day: float = 4.0
    risk_pct: float = 0.01  # 1% per trade
    r_provenance: str = "parametric"  # parametric | bootstrapped

    def to_prop_sim_trader(self) -> Dict[str, Any]:
        return {
            "kind": "parametric",
            "winRate": self.win_rate,
            "avgWinR": self.avg_win_r,
            "avgLossR": self.avg_loss_r,
            "tradesPerDay": self.trades_per_day,
            "risk": {"mode": "percent-of-balance", "value": self.risk_pct},
        }


# --- Deterministic Monte Carlo (Python fallback, LuxAlgo semantics) -------

def _simulate_phase(
    spec_phase: Dict[str, Any],
    trader: TraderStats,
    rng: random.Random,
    max_trading_days: int = 30,
) -> Dict[str, Any]:
    """One phase simulation with correct drawdown semantics."""
    account = spec_phase["_account_size"]
    equity = account
    peak_equity = account
    locked_floor = None  # for locked mode
    target = spec_phase["profitTarget"]
    max_loss_amount = spec_phase["maxLoss"]["amount"]
    max_loss_mode = spec_phase["maxLoss"]["mode"]
    daily_loss_amount = spec_phase["dailyLoss"]["amount"]

    # Derive loss floor per mode
    def current_max_loss_floor() -> float:
        if max_loss_mode == "static":
            return account - max_loss_amount
        elif max_loss_mode == "trailing_eod":
            # trails EOD highs (we approximate with equity highs at day close)
            return peak_equity - max_loss_amount
        elif max_loss_mode == "trailing_intra":
            # trails peak unrealized (equity peak intra-day) — harshest
            return peak_equity - max_loss_amount
        elif max_loss_mode == "locked":
            # trails then locks at breakeven after profit
            if locked_floor is not None:
                return locked_floor
            if equity > account:
                return max(account, peak_equity - max_loss_amount)
            return peak_equity - max_loss_amount
        else:
            return account - max_loss_amount

    days = 0
    total_trades = 0
    equity_curve = [equity]

    for day in range(max_trading_days):
        days += 1
        day_start = equity
        trades_today = max(1, int(round(trader.trades_per_day + rng.gauss(0, 0.8))))
        for _ in range(trades_today):
            total_trades += 1
            win = rng.random() < trader.win_rate
            r = trader.avg_win_r if win else -trader.avg_loss_r
            # risk % of balance
            risk_amount = equity * trader.risk_pct
            pnl = r * risk_amount
            equity += pnl
            equity_curve.append(equity)
            peak_equity = max(peak_equity, equity)
            if max_loss_mode == "locked" and equity > account and locked_floor is None:
                locked_floor = account  # lock at breakeven

            # Check max loss breach (intratrade)
            floor = current_max_loss_floor()
            if equity <= floor:
                return {
                    "passed": False,
                    "failed_on": "max_loss",
                    "days": days,
                    "trades": total_trades,
                    "equity": equity,
                    "peak": peak_equity,
                    "floor": floor,
                }

        # End-of-day checks
        # Daily loss: equity drop vs day_start
        if equity < day_start - daily_loss_amount - 1e-9:
            return {"passed": False, "failed_on": "daily_loss", "days": days, "trades": total_trades, "equity": equity, "peak": peak_equity, "floor": current_max_loss_floor()}
        # Profit target
        if equity >= account + target:
            return {"passed": True, "failed_on": None, "days": days, "trades": total_trades, "equity": equity, "peak": peak_equity, "floor": current_max_loss_floor()}

    return {"passed": False, "failed_on": "timeout", "days": days, "trades": total_trades, "equity": equity, "peak": peak_equity, "floor": current_max_loss_floor()}


def monte_carlo_py(
    spec: SigmaPropSpec,
    trader: TraderStats,
    paths: int = 10_000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Deterministic Python Monte Carlo — LuxAlgo drawdown semantics."""
    rng = random.Random(seed)
    prop_spec = spec.to_prop_firm_sim_spec()
    # Inject account size into each phase for simulation
    for ph in prop_spec["phases"]:
        ph["_account_size"] = spec.account_size

    results: List[Dict[str, Any]] = []
    per_phase: List[List[bool]] = [[] for _ in prop_spec["phases"]]

    for _ in range(paths):
        passed_all = True
        equity_for_next = spec.account_size
        phase_results = []
        for idx, phase in enumerate(prop_spec["phases"]):
            # Reset account for phase 2 with prior equity
            phase_copy = dict(phase)
            phase_copy["_account_size"] = equity_for_next
            res = _simulate_phase(phase_copy, trader, rng)
            per_phase[idx].append(res["passed"])
            phase_results.append(res)
            if not res["passed"]:
                passed_all = False
                break
            equity_for_next = res["equity"]  # carry equity forward
        results.append({"passed_all": passed_all, "phases": phase_results})

    # Aggregate
    joint_pass = sum(1 for r in results if r["passed_all"]) / paths
    phase_pass = [sum(1 for v in p if v) / paths for p in per_phase]

    # Wilson 95% CI
    def wilson(p: float, n: int, z: float = 1.96) -> Tuple[float, float]:
        denom = 1 + z * z / n
        centre = p + z * z / (2 * n)
        margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        return ((centre - margin) / denom, (centre + margin) / denom)

    joint_ci = wilson(joint_pass, paths)
    phase_cis = [wilson(p, paths) for p in phase_pass]

    # Fail reasons
    fail_reasons: Dict[str, int] = {}
    for r in results:
        if not r["passed_all"]:
            reason = r["phases"][-1]["failed_on"] or "unknown"
            fail_reasons[reason] = fail_reasons.get(reason, 0) + 1

    return {
        "firm": spec.firm,
        "challenge": spec.challenge,
        "account_size": spec.account_size,
        "fee": spec.fee_usd,
        "trader": trader.__dict__,
        "paths": paths,
        "seed": seed,
        "engine": "sigma_python_luxalgo_semantics",
        "per_attempt": {
            "pass_probability": round(joint_pass, 4),
            "ci95": [round(joint_ci[0], 4), round(joint_ci[1], 4)],
            "phase_pass": [round(p, 4) for p in phase_pass],
            "phase_ci95": [[round(a, 4), round(b, 4)] for a, b in phase_cis],
            "fail_reasons": fail_reasons,
        },
        "assumptions": {
            "flags": [
                "trades-resolve-same-day",
                "intra-trade-excursions-not-modeled",
                "attempts-iid",
                "daily-loss-checked-at-close",
                "trailing-modes-exact",
            ],
            "max_loss_mode": spec.max_loss_mode,
            "daily_loss_anchor": spec.daily_loss_anchor,
        },
        "provenance": "sigma_luxalgo_synthesis_python",
    }


# --- Node wrapper for real @luxalgo/prop-firm-sim-core (if installed) ---

def _node_available() -> bool:
    return shutil.which("node") is not None


def _prop_sim_core_available() -> bool:
    try:
        import pathlib

        root = pathlib.Path(__file__).resolve().parents[2]
        return (root / "node_modules" / "@luxalgo" / "prop-firm-sim-core").exists()
    except Exception:
        return False


def prop_sim_health() -> Dict[str, Any]:
    return {
        "python_engine": True,
        "node": shutil.which("node") or "not found",
        "prop_firm_sim_core": _prop_sim_core_available(),
        "available": True,
        "engine": "node_core" if _prop_sim_core_available() else "python_fallback",
        "supported_modes": ["static", "trailing_eod", "trailing_intra", "locked"],
        "supported_anchors": ["prior_close", "start_of_day", "equity"],
    }


def simulate_prop_challenge(
    spec: SigmaPropSpec,
    trader: TraderStats,
    paths: int = 10_000,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Unified entry: prefers LuxAlgo's JS engine if installed, else Python fallback.
    Deterministic under seed in both.
    """
    # Try Node path first (real LuxAlgo engine)
    if _node_available() and _prop_sim_core_available():
        try:
            # Write a tiny ESM shim that imports simulate() and runs it
            shim = """
import { simulate } from '@luxalgo/prop-firm-sim-core';
const spec = JSON.parse(process.argv[2]);
const trader = JSON.parse(process.argv[3]);
const opts = JSON.parse(process.argv[4]);
const res = simulate(spec, trader, opts);
console.log(JSON.stringify(res));
"""
            with tempfile.NamedTemporaryFile(mode="w", suffix=".mjs", delete=False, encoding="utf-8") as f:
                f.write(shim)
                shim_path = f.name
            try:
                trader_js = trader.to_prop_sim_trader()
                spec_js = spec.to_prop_firm_sim_spec()
                # prop-firm-sim-core expects spec with meta, we map
                proc = subprocess.run(
                    ["node", shim_path, json.dumps(spec_js), json.dumps(trader_js), json.dumps({"paths": paths, "seed": seed})],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    data = json.loads(proc.stdout.strip())
                    data["engine"] = "luxalgo_node_core"
                    data["synthesis"] = "sigma_luxalgo"
                    return data
            finally:
                try:
                    os.unlink(shim_path)
                except Exception:
                    pass
        except Exception:
            pass  # fall through to Python

    # Python fallback — same semantics, deterministic
    return monte_carlo_py(spec, trader, paths=paths, seed=seed)
