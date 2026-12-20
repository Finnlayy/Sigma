# Kronos Agent OS ↔ Sigma

This integration exposes Sigma's REST surface as **201 MCP tools** (`sigma_*`) for [Kronos Agent OS](https://github.com/spyrae/kronos-agent-os). It covers the core API, Sigma-specific routes, quant/M8, logs, paper-lab, strategies, market/research, and the existing Kraken MCP bridge. Webhooks, passkey ceremonies, WebSockets, and SSE streams are deliberately excluded: they are not agent-control operations and must not be replayed through a generic tool call.

## Security model

- **Paper-only.** The dispatcher rejects any nested `executionMode`, `execution_mode`, or `mode` set to `live`. The control plane also refuses all calls when Sigma has `SIGMA_LIVE_TRADING=1`. Do not enable live trading through Kronos.
- **Machine credential.** Set a high-entropy `SIGMA_KRONOS_TOKEN` in Sigma's environment and pass the same value to the MCP process. Every MCP call requires it; an unset token disables execution. The secret is never returned by status or written into audit records.
- **Operator credential.** The machine token can satisfy Sigma's operator gate for supported mutations (including Kraken bridge writes); it does not bypass Sigma's own route-level checks or the dispatcher gates. Keep the token private and restrict the MCP process and host.
- **Destructive confirmation.** Destructive catalog tools, CLI reset/halt, and mutating Kraken bridge tools require `confirm: true`. A missing confirmation returns `CONFIRMATION_REQUIRED` without making an API request. Confirmation acknowledges the specific tool call; it is not a live-trading override.
- **Audit.** Calls and gate failures append to JSONL. Secret-like argument fields are redacted; audit errors do not break Sigma operations. Protect and rotate the audit file according to local retention policy.
- **Network boundary.** Bind Sigma and the MCP process to trusted interfaces. The REST invoke endpoint is additionally protected by the machine token. Do not expose either service directly to the public internet.

## Sigma configuration

Add a secret (do not commit it) to Sigma's `.env` or service environment:

```dotenv
SIGMA_KRONOS_TOKEN=<long-random-secret>
# Optional:
SIGMA_API_URL=http://127.0.0.1:8000
SIGMA_KRONOS_TIMEOUT_S=120
SIGMA_KRONOS_AUDIT_PATH=/path/to/private/sigma-kronos-audit.jsonl
```

Restart Sigma after changing environment variables. If `SIGMA_KRONOS_TOKEN` is empty, the tools remain discoverable, but calls fail closed. `SIGMA_LIVE_TRADING=1` prevents the Kronos dispatcher from operating.

## MCP stdio setup in Kronos

The server is launched as a child process by Kronos; it communicates over stdin/stdout and sends logs to stderr. Run from the Sigma repository root so `app` imports resolve. Example static server configuration (adapt to the Kronos version's `servers.yaml` / MCP configuration format):

```yaml
mcp_servers:
  sigma:
    transport: stdio
    command: /absolute/path/to/Sigma/.venv/bin/python
    args: [-m, app.mcp.sigma_mcp_server]
    env:
      SIGMA_API_URL: http://127.0.0.1:8000
      SIGMA_KRONOS_TOKEN: ${SIGMA_KRONOS_TOKEN}
      SIGMA_KRONOS_AUDIT_PATH: /path/to/private/sigma-kronos-audit.jsonl
```

The process working directory must be the Sigma repository root. If Kronos doesn't support an explicit working directory, use a small launcher that `cd`s to Sigma and then `exec`s the Python module, or install Sigma as an importable package in the Kronos environment. Kronos should keep the tool set static and operator-managed; do not enable dynamic server registration just for this integration.

After adding the server, restart/reload Kronos and verify `sigma_health`, `sigma_blueprint`, `sigma_kronos_status`, and `sigma_kronos_tools`. `sigma_kronos_audit` exposes recent redacted calls. Discovery does not imply successful execution: calls fail closed until Sigma is reachable and the token is configured.

## MCP protocol

The stdio server supports MCP JSON-RPC `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`. Tool results use MCP `content` text and `isError`; all calls pass through the same dispatcher, paper-only and confirmation gates, and audit logger. Example call:

```json
{"name":"sigma_backtest_run","arguments":{"...":"..."}}
```

For tools marked destructive, include `"confirm": true` after reviewing the operation and its arguments. The MCP input schema advertises this property only for tools where it applies.

## REST control plane

Sigma also mounts these endpoints:

| Endpoint | Purpose | Auth |
|---|---|---|
| `GET /api/v1/kronos/status` | Control-plane metadata and tool counts; never returns the secret | Open |
| `GET /api/v1/kronos/tools` | Tool catalog | Open |
| `POST /api/v1/kronos/invoke` | Invoke one catalog tool in-process | `X-Sigma-Kronos-Token` |
| `GET /api/v1/kronos/audit?limit=50` | Recent redacted audit entries | Loopback, Kronos token, or passkey token |

Invoke body:

```json
{"tool":"sigma_health","arguments":{},"confirm":false}
```

The REST endpoint uses an in-process ASGI transport for the underlying Sigma API request, avoiding a loopback HTTP dependency. Tool execution errors are represented as `{"ok":false,"error":"..."}`; the endpoint returns this result object rather than raising for a tool-level failure.

## Tool coverage and boundaries

The catalog is generated from explicit tool definitions, not by blindly proxying arbitrary paths. It includes reads and controlled writes for strategy lifecycle, settings, manifests, backtests/GA, market data, risk/safety, M8/quant, research, logs, diagnostics, paper execution, and Kraken MCP tools. Operator-sensitive calls forward the machine credential through Sigma's operator-token contract. Schema and route details live in `app/kronos/tools.py`.

Some route handlers are intentionally fail-closed or placeholders (for example, AI suggestion can report `llm_unavailable`); the integration exposes the honest route result and does not promise capability Sigma does not have. Sigma still validates each request. Review every mutation in a paper environment before granting Kronos access.

## Tests

Run the repository suite and Kronos-specific tests with:

```bash
.venv/bin/python -m pytest tests/ -q
```
