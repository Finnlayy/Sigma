# Sigma × LuxAlgo Synthesis

> **Gracefully merge** — both stacks are Pine v6 natives. No rewrite, no sidecar replacement.
> Sigma owns the market feed (8 OHLC providers) and the lifecycle (M8/GA/Academy);
> LuxAlgo owns Library truth and prop drawdown semantics. PineTS executes either side.

## What came from where

| Capability | Sigma before | LuxAlgo before | Synthesis |
|---|---|---|---|
| Pine runtime | Generator + TV MCP | `vela-pinets` + `pinets-cli` (AGPL-3.0) | `sigma/luxalgo/v6_synthesis.py` + `pinets_bridge.py` — unified `# Sigma×LuxAlgo Pine v6` header, shared lint, fail-closed `lint-only` when Node missing |
| OHLC | `app/ingestion/providers/` 8 providers + `tv_scraper` :8001 | Binance direct only | `pinets_bridge.run_pinets_with_sigma_candles()` — Sigma's multi-provider feeds PineTS |
| Library | — | 800+ indicators/concepts `luxalgo.com/library` | MCP `library_search/get_concept/get_indicator` via `LuxAlgoMCPClient` (public-docs fallback when offline) |
| Prop tester | P&L guards, M8 sizing | `@luxalgo/prop-firm-sim` 4 loss modes, daily loss anchor, Monte Carlo | `sigma/luxalgo/prop_tester.py` — Python fallback + optional Node `prop-firm-sim-core` via `simulate_prop_challenge()` |
| Charts | TradingView MCP | Vela WebGL2 + in-chat live charts | `LuxAlgoChartPanel` — `https://vela.luxalgo.com/chart?symbol=…` + optional `chart_open/command` via MCP |
| Alerts | TV webhook → SafetyGuard | webhook idempotency pattern | `v6_synthesis.strategy_to_luxalgo_quant_payload()` carries `idempotency_key` (TV `timenow` ms) |

## API (added, never removed)

```
GET  /api/v1/luxalgo/health            # synthesis fingerprint (mcp_url, pinets, prop_sim, library)
GET  /api/v1/luxalgo/tools             # LuxAlgo MCP tools/list (stub offline, HTTP live)
GET  /api/v1/luxalgo/library/search
GET  /api/v1/luxalgo/library/concept/{slug}
GET  /api/v1/luxalgo/library/indicator/{slug}
GET  /api/v1/pinets/health
POST /api/v1/pinets/validate
POST /api/v1/pinets/run                 # Sigma OHLC → pinets (or lint-only offline)
GET  /api/v1/prop-sim/health
POST /api/v1/prop-sim/simulate
POST /api/v1/prop-sim/from-m8          # Sigma M8 → prop sim
```

## UI

New panels (all registered in `PANEL_REGISTRY` / `PANEL_TITLES`):

- **LuxAlgo Library** — search + open concept/indicator
- **PineTS Runner** — edit Pine v6, lint, run via Sigma feed
- **Prop Firm Sim** — firm/challenge/mode/winRate/risk → pass prob + Wilson CI, fail reasons
- **Vela Chart** — live Vela chart + inline iframe

## Env

`SIGMA_LUXALGO_MCP_URL` (default `https://mcp.luxalgo.com/mcp`, public, no key for charts).  
`SIGMA_LUXALGO_TOKEN` / `LUXALGO_API_TOKEN` optional (prop/payment).  
Aliases `LUXALGO_MCP_URL` honoured — matches `SigmaConfig.luxalgo_mcp_url`.

## License

Sigma MIT. LuxAlgo pieces under MIT (`@luxalgo/mcp` = `mcp@2.1.0`, `@luxalgo/vela`, `prop-firm-sim`) and AGPL-3.0 (`pinets-cli`). AGPL boundary: `pinets-cli` is **not vendored** — executed via `npx --yes pinets-cli` or lint-only fallback, so Sigma distribution does not include AGPL source. If you bundle `pinets` into your image, respect AGPL-3.0 (source offer).

## Deployment

Nothing to deploy beyond `npm run build` + Python process. Optional:

```bash
# Enable live PineTS (otherwise lint-only)
npm install pinets-cli --save-dev   # AGPL notice applies to your image

# Enable LuxAlgo Node prop engine (otherwise Python deterministic fallback)
npm install @luxalgo/prop-firm-sim-core

# Or run LuxAlgo's MCP stdio → HTTP bridge and point SIGMA_LUXALGO_MCP_URL at it
```

`vercel.json`/Docker: no new services. `:3000` UI + core API stay as before; `:8001` scraper remains optional.

## Files

- `sigma/luxalgo/v6_synthesis.py` — header/lint/transpile + quant payload helpers
- `sigma/luxalgo/pinets_bridge.py` — Node presence check + `run_pinets` + Sigma-fed runner
- `sigma/luxalgo/prop_tester.py` — `SigmaPropSpec` / `TraderStats` / `monte_carlo_py` / `simulate_prop_challenge`
- `app/mcp/LuxAlgoMCPClient.py` — HTTP JSON-RPC + `FakeLuxAlgoTransport` for tests
- `app/services/pinets_service.py`, `app/services/prop_sim_service.py` — service layers for routes
- `app/server/routes_sigma.py` — `luxalgo/*`, `pinets/*`, `prop-sim/*`
- `src/components/sigma/LuxAlgoPanels.tsx` — 4 panels (+ `LuxAlgoSynthesisStatus` card)
- `src/lib/sigmaApi.ts` — `luxalgoHealth/Tools/Library*/pinets*/propSim*`
