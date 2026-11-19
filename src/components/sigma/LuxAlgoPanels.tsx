/**
 * LuxAlgo × Sigma synthesis panels
 * - LuxAlgo Library search (800+ indicators/concepts)
 * - PineTS local runner (LuxAlgo pinets)
 * - Prop Firm Simulator (LuxAlgo prop-firm-sim semantics)
 * - Vela/LuxAlgo chart bridge
 */
import { useCallback, useEffect, useState } from "react";
import { Activity, Beaker, BookOpen, FlaskConical, Trophy, Code2, Play, RefreshCw, Search, Sparkles, ShieldCheck } from "lucide-react";
import { sigmaApi } from "../../lib/sigmaApi";
import { PanelShell, Stat, usePoll } from "./panels";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

function IconBtn({ onClick, title, children }: { onClick: () => void; title: string; children: React.ReactNode }) {
  return (
    <button
      onClick={onClick}
      title={title}
      aria-label={title}
      className="rounded border border-zinc-700 p-1 text-zinc-400 transition hover:border-sky-500 hover:text-sky-400 focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:outline-none"
    >
      {children}
    </button>
  );
}

// --- Library Panel ---

export function LuxAlgoLibraryPanel() {
  const [query, setQuery] = useState("rsi");
  const [results, setResults] = useState<any[]>([]);
  const [selected, setSelected] = useState<any | null>(null);
  const [loading, setLoading] = useState(false);

  const search = useCallback(async () => {
    setLoading(true);
    try {
      const r = await sigmaApi.luxalgoLibrarySearch(query, 10);
      setResults(r?.results || r?.data || []);
    } catch { /* ignore */ }
    setLoading(false);
  }, [query]);

  useEffect(() => { void search(); }, [search]);

  const openConcept = async (slug: string) => {
    const r = await sigmaApi.luxalgoLibraryConcept(slug);
    setSelected(r);
  };

  return (
    <PanelShell title="LuxAlgo Library" icon={<BookOpen size={13} className="text-sky-400" />} actions={<IconBtn onClick={() => void search()} title="Search"><Search size={12} /></IconBtn>}>
      <div className="mb-2 text-[10px] text-zinc-500">800+ concepts + 800+ indicators — Pine v6 source + Vela chart link. Synthesis: Sigma strategy uses same IDs.</div>
      <div className="mb-2 flex gap-1">
        <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void search()} placeholder="search rsi, order blocks, supertrend..." className="flex-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-[11px]" />
        <Button size="sm" className="h-7" onClick={() => void search()} disabled={loading}>{loading ? "..." : "Search"}</Button>
      </div>
      <div className="grid max-h-60 gap-1 overflow-auto">
        {results.map((r: any, i: number) => (
          <button key={i} onClick={() => r.slug && void openConcept(r.slug)} className="flex items-center justify-between rounded border border-zinc-800 bg-zinc-900/40 px-2 py-1 text-left hover:border-sky-700">
            <span className="font-mono text-[11px] text-zinc-200">{r.name || r.slug} <span className="text-zinc-500 text-[10px]">{r.kind} · {r.family}</span></span>
            <span className="text-[10px] text-sky-400">{r.chart_url ? "Vela ↗" : ""}</span>
          </button>
        ))}
        {!results.length && <div className="text-[11px] text-zinc-600">No results yet — try &quot;rsi&quot; or &quot;supertrend&quot;.</div>}
      </div>
      {selected && (
        <div className="mt-3 rounded border border-zinc-800 bg-zinc-950/50 p-2">
          <div className="font-mono text-[11px] font-semibold text-zinc-200">{selected.name || selected.slug}</div>
          <div className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap text-[10px] text-zinc-400">{(selected.content_markdown || selected.content || "").slice(0, 2000)}</div>
          {selected.chart_url && <a href={selected.chart_url} target="_blank" rel="noopener noreferrer" className="mt-1 inline-block text-[10px] text-sky-400 hover:underline">Open in Vela ↗</a>}
        </div>
      )}
    </PanelShell>
  );
}

// --- Pinets Runner Panel ---

export function PinetsRunnerPanel() {
  const [code, setCode] = useState(`//@version=6
indicator("SMA Cross Sigma×LuxAlgo", overlay=true)
fast = ta.sma(close, 9)
slow = ta.sma(close, 21)
plot(fast, "Fast", color=color.blue)
plot(slow, "Slow", color=color.red)
long = ta.crossover(fast, slow)
short = ta.crossunder(fast, slow)
plotshape(long, "Long", shape.triangleup, location.belowbar, color.green)
plotshape(short, "Short", shape.triangledown, location.abovebar, color.red)
`);
  const [symbol, setSymbol] = useState("BTC/USD");
  const [interval, setInterval] = useState(60);
  const [result, setResult] = useState<any | null>(null);
  const [health, setHealth] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { void sigmaApi.pinetsHealth().then(setHealth); }, []);

  const run = async () => {
    setBusy(true);
    try {
      const r = await sigmaApi.pinetsRun({ code, symbol, interval, candles: 200, warmup: 50 });
      setResult(r);
    } catch (e: any) {
      setResult({ ok: false, error: String(e) });
    }
    setBusy(false);
  };

  const validate = async () => {
    const r = await sigmaApi.pinetsValidate(code);
    setResult(r);
  };

  return (
    <PanelShell title="PineTS Runner (LuxAlgo)" icon={<Code2 size={13} className="text-violet-400" />} actions={<><IconBtn onClick={() => void sigmaApi.pinetsHealth().then(setHealth)} title="Health"><Activity size={12} /></IconBtn><IconBtn onClick={run} title="Run"><Play size={12} /></IconBtn></>}>
      <div className="mb-1 flex gap-1 font-mono text-[10px] text-zinc-500">
        <span className={`rounded px-1 ${health?.available ? "bg-emerald-500/20 text-emerald-400" : "bg-zinc-800 text-zinc-500"}`}>{health?.provider || "..."} {health?.available ? "ready" : "lint-only"}</span>
        <span>Node {health?.node || "?"}</span>
        <span className="ml-auto">{health?.pinets_version || ""}</span>
      </div>
      <div className="mb-1 flex gap-1">
        <input value={symbol} onChange={(e) => setSymbol(e.target.value)} className="w-24 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-[11px]" />
        <select value={interval} onChange={(e) => setInterval(Number(e.target.value))} className="rounded border border-zinc-700 bg-zinc-900 px-1 py-1 text-[11px]"><option value={1}>1m</option><option value={5}>5m</option><option value={15}>15m</option><option value={60}>1h</option><option value={240}>4h</option><option value={1440}>1D</option></select>
        <Button size="sm" className="h-7" onClick={validate}>Lint</Button>
        <Button size="sm" className="h-7 bg-violet-600 hover:bg-violet-500" onClick={run} disabled={busy}>{busy ? "..." : "Run PineTS"}</Button>
      </div>
      <textarea value={code} onChange={(e) => setCode(e.target.value)} spellCheck={false} className="h-48 w-full resize-y rounded border border-zinc-800 bg-black/60 p-2 font-mono text-[11px] leading-relaxed text-emerald-300" />
      {result && (
        <div className="mt-2 rounded border border-zinc-800 bg-zinc-900/40 p-2">
          <div className="font-mono text-[10px] text-zinc-400">lint ok={String(result.lint?.ok ?? result.ok)} issues={result.lint?.issues?.join(", ") || "—"} warnings={result.lint?.warnings?.join(", ") || "—"}</div>
          <div className="mt-1 max-h-40 overflow-auto font-mono text-[10px] text-zinc-300">{JSON.stringify(result.plots || result, null, 2).slice(0, 2500)}</div>
          {result.error && <div className="mt-1 text-[10px] text-red-400">{result.error}</div>}
        </div>
      )}
      <div className="mt-1 text-[10px] text-zinc-600">Sigma OHLC (binance/mexc/...) → PineTS. Same Pine v6 passes both Sigma & LuxAlgo linters.</div>
    </PanelShell>
  );
}

// --- Prop Firm Sim Panel ---

export function PropFirmSimPanel() {
  const [firm, setFirm] = useState("ftmo");
  const [challenge, setChallenge] = useState("100k-2step");
  const [account, setAccount] = useState(100000);
  const [maxLossMode, setMaxLossMode] = useState("trailing_intra");
  const [winRate, setWinRate] = useState(0.48);
  const [risk, setRisk] = useState(1.0);
  const [result, setResult] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [health, setHealth] = useState<any | null>(null);

  useEffect(() => { void sigmaApi.propSimHealth().then(setHealth); }, []);

  const simulate = async () => {
    setBusy(true);
    try {
      const r = await sigmaApi.propSimSimulate({
        firm, challenge, account_size: account, max_loss_mode: maxLossMode, win_rate: winRate, risk_pct: risk / 100, paths: 5000, seed: 42,
      });
      setResult(r);
    } catch (e: any) {
      setResult({ error: String(e) });
    }
    setBusy(false);
  };

  return (
    <PanelShell title="Prop Firm Simulator" icon={<Trophy size={13} className="text-amber-400" />} actions={<IconBtn onClick={() => void sigmaApi.propSimHealth().then(setHealth)} title="Health"><RefreshCw size={12} /></IconBtn>}>
      <div className="mb-1 font-mono text-[10px] text-zinc-500">LuxAlgo @prop-firm-sim-core semantics — 4 loss modes, daily loss, real odds (not binomial). Engine: {health?.engine || "..."}</div>
      <div className="grid grid-cols-2 gap-1">
        <label className="text-[10px] text-zinc-500">Firm <input value={firm} onChange={(e) => setFirm(e.target.value)} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 font-mono text-[11px]" /></label>
        <label className="text-[10px] text-zinc-500">Challenge <input value={challenge} onChange={(e) => setChallenge(e.target.value)} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 font-mono text-[11px]" /></label>
        <label className="text-[10px] text-zinc-500">Account <input type="number" value={account} onChange={(e) => setAccount(Number(e.target.value))} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 font-mono text-[11px]" /></label>
        <label className="text-[10px] text-zinc-500">Loss mode <select value={maxLossMode} onChange={(e) => setMaxLossMode(e.target.value)} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 text-[11px]"><option value="static">static</option><option value="trailing_eod">trailing EOD</option><option value="trailing_intra">trailing intra</option><option value="locked">locked</option></select></label>
        <label className="text-[10px] text-zinc-500">Win rate <input type="number" step={0.01} min={0} max={1} value={winRate} onChange={(e) => setWinRate(Number(e.target.value))} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 font-mono text-[11px]" /></label>
        <label className="text-[10px] text-zinc-500">Risk% <input type="number" step={0.1} value={risk} onChange={(e) => setRisk(Number(e.target.value))} className="w-full rounded border border-zinc-700 bg-zinc-900 px-1 py-0.5 font-mono text-[11px]" /></label>
      </div>
      <Button size="sm" className="mt-2 h-7 w-full bg-amber-600 hover:bg-amber-500" onClick={() => void simulate()} disabled={busy}>{busy ? "Simulating..." : "Simulate 5k paths"}</Button>
      {result && !result.error && (
        <div className="mt-2 space-y-1">
          <div className="grid grid-cols-3 gap-1">
            <Stat label="Pass prob" value={`${(result.per_attempt?.pass_probability * 100 || 0).toFixed(1)}%`} tone="text-emerald-400" />
            <Stat label="Joint CI" value={`${((result.per_attempt?.ci95?.[0] || 0) * 100).toFixed(1)}–${((result.per_attempt?.ci95?.[1] || 0) * 100).toFixed(1)}%`} />
            <Stat label="Paths" value={result.paths || 5000} />
          </div>
          <div className="rounded border border-zinc-800 bg-zinc-900/40 p-1 font-mono text-[10px] text-zinc-400">Fails: {JSON.stringify(result.per_attempt?.fail_reasons || result.fail_reasons || {})} · Assumptions: {(result.assumptions?.flags || []).join(", ").slice(0, 120)}</div>
          <details className="rounded border border-zinc-800 bg-zinc-950/50 p-1"><summary className="text-[10px] text-zinc-500">Raw JSON</summary><pre className="max-h-60 overflow-auto font-mono text-[9px] text-zinc-300">{JSON.stringify(result, null, 2).slice(0, 4000)}</pre></details>
        </div>
      )}
      {result?.error && <div className="mt-1 text-[10px] text-red-400">{result.error}</div>}
      <div className="mt-1 text-[10px] text-zinc-600">Same engine as LuxAlgo hosted simulator, deterministic under seed — Sigma M8 maps to trailing modes.</div>
    </PanelShell>
  );
}

// --- LuxAlgo Chart Bridge Panel ---

export function LuxAlgoChartPanel() {
  const [symbol, setSymbol] = useState("BTC");
  const [timeframe, setTimeframe] = useState("4h");
  const [chartId, setChartId] = useState("");
  const [last, setLast] = useState<any | null>(null);

  const open = async () => {
    const r = await sigmaApi.luxalgoHealth().then(() => sigmaApi.luxalgoTools()).catch(() => null);
    // Direct Vela fallback: just construct URL
    const url = `https://vela.luxalgo.com/chart?symbol=${encodeURIComponent(symbol)}&timeframe=${timeframe}`;
    setLast({ chart_url: url, symbol, timeframe, note: r ? "MCP tools available" : "Vela direct link (MCP optional)" });
    setChartId(`${symbol}-${timeframe}-${Date.now()}`);
  };

  return (
    <PanelShell title="Vela Chart (LuxAlgo)" icon={<Activity size={13} className="text-cyan-400" />} actions={<IconBtn onClick={open} title="Open"><Play size={12} /></IconBtn>}>
      <div className="mb-1 text-[10px] text-zinc-500">Live Vela chart in chat — same @luxalgo/vela WebGL2 core. Opens on mcp.luxalgo.com, streams Binance/Hyperliquid.</div>
      <div className="flex gap-1">
        <input value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="BTC, binance:BTCUSDT, hyperliquid:BTC" className="flex-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-[11px]" />
        <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)} className="rounded border border-zinc-700 bg-zinc-900 px-1 py-1 text-[11px]"><option>1m</option><option>5m</option><option>15m</option><option>1h</option><option>4h</option><option>1D</option><option>1W</option></select>
        <Button size="sm" className="h-7" onClick={open}>Open</Button>
      </div>
      {last && (
        <div className="mt-2 rounded border border-zinc-800 bg-zinc-900/40 p-2">
          <div className="font-mono text-[11px] text-zinc-200">{last.symbol} {last.timeframe} · {last.chart_id || chartId}</div>
          <a href={last.chart_url} target="_blank" rel="noopener noreferrer" className="text-[11px] text-sky-400 hover:underline">Open in Vela ↗</a>
          <div className="mt-1 text-[10px] text-zinc-500">{last.note}</div>
          <iframe src={last.chart_url} title="Vela chart" className="mt-2 h-64 w-full rounded border border-zinc-800" />
        </div>
      )}
    </PanelShell>
  );
}

export const LUXALGO_PANELS: Record<string, React.ComponentType> = {
  LuxAlgoLibraryPanel,
  PinetsRunnerPanel,
  PropFirmSimPanel,
  LuxAlgoChartPanel,
};

// Synthesis status card for System panel
export function LuxAlgoSynthesisStatus() {
  const [h, setH] = useState<any>(null);
  useEffect(() => { void sigmaApi.luxalgoHealth().then(setH).catch(() => setH({ error: "offline" })); }, []);
  return (
    <Card className="border-zinc-800 bg-zinc-900/40 p-2">
      <div className="mb-1 flex items-center gap-2 text-[11px] font-semibold text-zinc-200"><Sparkles size={12} className="text-violet-400" /> LuxAlgo × Sigma Synthesis</div>
      <div className="grid grid-cols-2 gap-1 font-mono text-[10px] text-zinc-500">
        <span>MCP: {h?.mcp_url || "https://mcp.luxalgo.com/mcp"} {h?.available ? "✓" : "○"}</span>
        <span>Pinets: {h?.pinets?.provider || "lint-only"}</span>
        <span>PropSim: {h?.prop_sim?.engine || "python_fallback"}</span>
        <span>Library: {h?.library ? "ready" : "public"}</span>
      </div>
      <div className="mt-1 text-[10px] text-zinc-600">Both native Pine v6 · unified lint · paper only · same tester semantics</div>
    </Card>
  );
}
