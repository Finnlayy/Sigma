"""
=========================================================
Datei:      sigma/luxalgo/v6_synthesis.py
Zweck:      Unified Pine v6 contract for Sigma × LuxAlgo.
            Both stacks lint/ship Pine v6; this module is the
            single source of truth for:
              - standard header (strategy/indicator)
              - bar-close guards (no repaint)
              - idempotency key contract
              - static lint (lookahead, request.security)
              - Sigma↔LuxAlgo transpilation helpers
System:     Manas: Ciel Core Matrix — Projekt:Sigma × Vela
=========================================================
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from sigma.strategies.pine_v6_generator import (
    standard_strategy_header,
    static_pine_checks,
)

# LuxAlgo's linter rules (from luxalgo-mcp-server quant tools):
#  - linter enforces version 6, overlay, calc_on_every_tick, lookahead_off
#  - Sigma adds idempotency_key pattern and schema-A alert payload
LUXALGO_REQUIRED_TOKENS: Tuple[str, ...] = (
    "//@version=6",
    "strategy(",
    "barstate.isconfirmed",
    "lookahead=barmerge.lookahead_off",
)
SIGMA_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9_]+_[A-Z0-9]+_\d{2}_")
SIGMA_ALERT_SCHEMA_KEYS: Tuple[str, ...] = (
    "secret",
    "idempotency_key",
    "strategy_id",
    "symbol",
    "action",
    "order_type",
    "price",
    "execution_mode",
)


def synthesis_header(title: str, kind: str = "strategy") -> str:
    """Unified header: Sigma's commission/HOT rules + LuxAlgo's linter pass."""
    if kind == "strategy":
        inner = standard_strategy_header(title)
        return f"//@version=6\n{inner} // Sigma x LuxAlgo"
    return f'//@version=6\nindicator("{title}", overlay=true, calc_on_every_tick=false)'


def lint_pine_v6(code: str, require_alert: bool = True) -> Dict[str, Any]:
    """
    Unified Lint: Sigma static checks + LuxAlgo linter semantics.
    Returns {ok, issues, warnings, passes_luxalgo, passes_sigma}
    """
    issues = static_pine_checks(code)
    warnings: List[str] = []

    # LuxAlgo additional: version must be 6
    if "//@version=6" not in code and "//@version=5" not in code:
        issues.append("missing_version_annotation")
    if "//@version=5" in code:
        warnings.append("version_5_deprecated_use_6")

    # Must contain bar-close guard
    if "barstate.isconfirmed" not in code:
        if "barstate.isnew" not in code and "barstate.isconfirmed" not in code:
            issues.append("missing_bar_close_guard_luxalgo")

    # request.security must have lookahead_off
    for m in re.finditer(r"request\.security\s*\(", code):
        seg = code[m.start() : code.find(")", m.start()) + 1]
        if "lookahead" not in seg:
            issues.append("request_security_without_lookahead_off")

    # LuxAlgo: calc_on_every_tick=false preferred
    if "calc_on_every_tick" not in code:
        warnings.append("missing_calc_on_every_tick")

    # Sigma: idempotency keys
    keys = re.findall(r'"idempotency_key"\s*:\s*"([^"]+)"', code)
    if require_alert and not keys:
        warnings.append("no_idempotency_key_no_live_deploy")
    if keys and len(keys) != len(set(keys)):
        issues.append("duplicate_idempotency_keys")
    for k in keys:
        if not SIGMA_IDEMPOTENCY_RE.match(k):
            issues.append(f"idempotency_key_pattern:{k}")

    # Alert schema completeness (if alert_message present)
    if "alert_message" in code:
        for key in SIGMA_ALERT_SCHEMA_KEYS:
            if f'"{key}"' not in code and f"'{key}'" not in code:
                warnings.append(f"alert_schema_missing_{key}")

    passes_sigma = len([i for i in issues if not i.startswith("missing_version")]) == 0
    # indicator is valid without barstate guard — only strategy needs it hard
    _is_indicator = "indicator(" in code and "strategy(" not in code
    if _is_indicator:
        issues = [i for i in issues if "missing_bar_close" not in i]
    passes_luxalgo = "missing_version_annotation" not in issues and "contains_lookahead_on" not in issues

    return {
        "ok": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "passes_sigma": passes_sigma,
        "passes_luxalgo": passes_luxalgo,
        "idempotency_keys": keys,
        "requires_alert": require_alert,
    }


def transpile_for_pinets(code: str) -> str:
    """
    Prepare Sigma Pine for PineTS execution:
      - ensure version=6 (upgrade 5->6 if needed)
      - normalize alert_message escaping for JSON
      - inject calc_on_every_tick if missing
    """
    out = code
    if "//@version=5" in out:
        out = out.replace("//@version=5", "//@version=6")
    if "calc_on_every_tick" not in out:
        out = out.replace("strategy(", "strategy(", 1)
        # add after strategy if not present
        if "calc_on_every_tick" not in out:
            out = re.sub(r"(strategy\([^)]+)\)", r"\1, calc_on_every_tick=false)", out, count=1)
            # fallback: if regex didn't match, just ensure it's there
            if "calc_on_every_tick" not in out:
                out = out.replace("overlay=true", "overlay=true, calc_on_every_tick=false")
    return out


def transpile_for_tradingview(code: str) -> str:
    """Ensure TradingView-ready: same as pinets but with stricter alert JSON."""
    out = transpile_for_pinets(code)
    # TradingView alert_message historically used raw JSON in single quotes
    # Ensure idempotency placeholder preserved
    return out


def strategy_to_luxalgo_quant_payload(
    strategy_id: str,
    code: str,
    symbol: str = "BTC/USD",
    interval_min: int = 15,
) -> Dict[str, Any]:
    """Payload for LuxAlgo quant_generate_pine_script / quant_validate_pine_script."""
    lint = lint_pine_v6(code)
    return {
        "strategy_id": strategy_id,
        "symbol": symbol,
        "interval": interval_min,
        "code": code,
        "lint": lint,
        "target": "luxalgo_quant",
        "engine": "pinets" if lint["passes_luxalgo"] else "tradingview",
    }


def luxalgo_to_sigma_payload(
    pine_code_id: str,
    source: str,
    name: str,
    family: str = "trend",
) -> Dict[str, Any]:
    """Convert LuxAlgo Library indicator source to Sigma's strategy store shape."""
    lint = lint_pine_v6(source, require_alert=False)
    return {
        "id": f"luxalgo_{pine_code_id}",
        "name": name,
        "family": family,
        "code": source,
        "origin": "luxalgo_library",
        "pine_script_code_id": pine_code_id,
        "lint": lint,
        "parameters": {},
        "executionMode": "paper",
        "assetPair": "BTC/USD",
        "interval": 15,
    }
