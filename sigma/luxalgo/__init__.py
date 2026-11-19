"""
sigma.luxalgo — Graceful synthesis of Projekt:Sigma × LuxAlgo

Both systems are Pine Script® v6 natives:
  - Sigma: Pine v6 for Kraken-paper alerts, M8 lifecycle, prop-style funding
  - LuxAlgo: PineTS runtime, Vela chart, Library (800+ indicators), prop-firm-sim

This package is the synthesis layer:
  * v6_synthesis  — unified Pine v6 header/lint, shared idempotency contract
  * pinets_bridge — local Pine execution via PineTS (no TV round-trip)
  * prop_tester   — prop challenge Monte Carlo that unifies Sigma's M8/Badges
                   with LuxAlgo's drawdown semantics (static/trailing/locked)
  * mcp           — MCP surface that exposes both stacks as one toolset
"""
