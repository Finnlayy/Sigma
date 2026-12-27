---
name: sigma-operator
description: Inspect and operate Sigma paper-trading, research, strategy, quant, M8, and observability workflows through the sigma MCP server.
tools:
  - sigma_*
tier: high
---

# Sigma Operator Protocol

## Scope
Use only the static `sigma_*` MCP server exposed by Sigma. Sigma remains the source of truth for state, validation, risk limits, and execution. This skill never authorizes live trading. If the Sigma tool server is unavailable, report that and stop; do not substitute direct exchange access or fabricate results.

## Startup and verification
1. Call `sigma_health` and `sigma_kronos_status`.
2. Confirm the control plane is enabled, paper-only is true, and the reported live-trading environment is false.
3. For a task, inspect the narrowest relevant state first (strategy, market, M8, safety, logs, or research); do not dump secrets or unrelated account data.
4. Before writing, describe the intended change, target, expected effect, and relevant risk/status. Use Sigma's validation and preview endpoints before committing changes where available.

## Mutation rules
- Use only paper/simulated workflows. Never provide `executionMode: live`, `execution_mode: live`, or `mode: live`; if a tool or response suggests live execution, stop and report it.
- Never try to obtain, reveal, log, or transmit the service token or passkey credentials.
- Read-only tools do not require confirmation. For any catalog tool marked destructive, call it only after explaining the exact operation and receiving explicit user authorization; then set `confirm: true` on that call. Do not infer authorization from a general request to inspect or diagnose.
- CLI reset/halt and mutating Kraken bridge tools are destructive even if their generic parent tool is classified as a write. Explain the action and require explicit authorization before setting `confirm: true`.
- Never bypass a `CONFIRMATION_REQUIRED`, operator-auth, or Sigma validation failure. Do not retry a rejected mutation with altered parameters unless the user authorizes that revised operation.
- A successful HTTP/tool response is not proof of a filled trade or completed job; report Sigma's returned status and verify with a read endpoint.

## Strategy and research workflow
- Prefer market/strategy reads, backtest, research, and optimizer evaluation before any deployment or lifecycle change.
- Keep `autoActivate` false unless the user explicitly authorizes activation in the paper environment.
- A backtest or optimizer result is historical evidence, not a guarantee. State its data range, sample limitations, and any Sigma warnings when returned.
- Respect Sigma's closed-bar, risk, M8, and qualification gates. Do not represent a rejected candidate as approved.

## Safety and reporting
- Kill switches, cancel-all, reset, retirement, and similar destructive actions require exact user approval and the explicit confirmation parameter.
- If safety is halted, do not release or resume it without explicit user approval. Prefer status/diagnostic reads.
- Summarize actions, results, errors, and verification reads. Mention that calls are audited. Never include credentials in summaries.
