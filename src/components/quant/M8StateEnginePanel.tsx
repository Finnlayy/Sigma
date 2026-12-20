import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, Layers, PiggyBank, RefreshCw, Skull } from "lucide-react";
import { safeFetchJson } from "../../lib/api";
import { StrategyCard, type M8InstanceState } from "../StrategyCard";
import { MfeMaeScatter, type AutopsyEvent } from "../MfeMaeScatter";

type M8Snapshot = {
  states: Record<string, M8InstanceState>;
  count?: number;
  specVersion?: string;
};

/** Dedicated Sigma Terminal panel for M8 lifecycle visibility and controls. */
export default function M8StateEnginePanel() {
  const [snapshot, setSnapshot] = useState<M8Snapshot>({ states: {} });
  const [vault, setVault] = useState<any>(null);
  const [autopsies, setAutopsies] = useState<AutopsyEvent[]>([]);
  const [zoneDist, setZoneDist] = useState<Record<string, number> | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      const [states, nextVault, auto] = await Promise.all([
        safeFetchJson<M8Snapshot>("/api/m8/states", undefined, 5000),
        safeFetchJson<any>("/api/m8/vault", undefined, 5000),
        safeFetchJson<{ events: AutopsyEvent[]; zoneDistribution: Record<string, number> }>(
          "/api/m8/autopsies?limit=120",
          undefined,
          5000,
        ),
      ]);
      if (!states) {
        setError("M8 state feed unavailable");
        return;
      }
      setSnapshot(states);
      if (nextVault) setVault(nextVault);
      if (auto) {
        setAutopsies(auto.events ?? []);
        setZoneDist(auto.zoneDistribution ?? null);
      }
      setError("");
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 10000);
    return () => clearInterval(timer);
  }, [refresh]);

  const mutate = async (id: string, action: "promote" | "quarantine" | "retire") => {
    const descriptions = {
      promote: `Re-promote ${id} to ACTIVE?`,
      quarantine: `Move ${id} to QUARANTINED?`,
      retire: `Permanently retire ${id}? This transition is terminal.`,
    };
    if (!window.confirm(descriptions[action])) return;
    try {
      const response = await fetch(`/api/m8/${encodeURIComponent(id)}/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "operator-dashboard" }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        setError(payload.detail ?? `M8 ${action} failed (${response.status})`);
        return;
      }
      await refresh();
    } catch {
      setError(`M8 ${action} failed: API unavailable`);
    }
  };

  const states = Object.entries(snapshot.states ?? {});
  const counts = useMemo(() => states.reduce<Record<string, number>>((acc, [, item]) => {
    const status = item.status || "UNKNOWN";
    acc[status] = (acc[status] ?? 0) + 1;
    return acc;
  }, {}), [snapshot.states]);

  return (
    <section className="h-full min-h-0 overflow-auto bg-slate-950 p-4 text-slate-100">
      <header className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-cyan-900/50 bg-slate-900/80 p-4">
        <div className="flex items-center gap-3">
          <Layers className="h-5 w-5 text-cyan-400" />
          <div>
            <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-100">
              M8 State Engine — ACTIVE → THROTTLED → QUARANTINED → RETIRED
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Instance lifecycle · Vault profit sweep · Trade autopsies · refresh every 10s
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={refreshing}
          className="flex items-center gap-2 rounded-lg border border-cyan-700/60 bg-cyan-950/50 px-3 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-900/60 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </header>

      {error && <div role="alert" className="mb-3 rounded border border-red-800 bg-red-950/40 p-2 text-xs text-red-300">{String(error)}</div>}

      <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {["ACTIVE", "THROTTLED", "QUARANTINED", "RETIRED"].map((status) => (
          <div key={status} className="rounded-lg border border-slate-800 bg-slate-900/70 p-3">
            <div className="text-[10px] font-semibold tracking-wider text-slate-500">{status}</div>
            <div className="mt-1 font-mono text-xl font-bold text-slate-100">{counts[status] ?? 0}</div>
          </div>
        ))}
      </div>

      <div className="grid grid-cols-1 gap-4 2xl:grid-cols-12">
        <div className="2xl:col-span-8">
          <div className="mb-2 flex items-center justify-between text-xs text-slate-400">
            <span>{states.length} tracked instances</span>
            <span>{snapshot.specVersion ? `Spec ${snapshot.specVersion}` : "M8 runtime"}</span>
          </div>
          {states.length ? (
            <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
              {states.map(([id, state]) => (
                <div key={id} className="space-y-1">
                  <StrategyCard
                    state={state}
                    name={state.strategy_id.split("__")[0]}
                    symbol={state.strategy_id.split("__")[1]}
                    onPromote={state.status !== "ACTIVE" && state.status !== "RETIRED"
                      ? (strategyId) => void mutate(strategyId, "promote")
                      : undefined}
                    onQuarantine={state.status !== "QUARANTINED" && state.status !== "RETIRED"
                      ? (strategyId) => void mutate(strategyId, "quarantine")
                      : undefined}
                  />
                  {state.status !== "RETIRED" && (
                    <button
                      type="button"
                      onClick={() => void mutate(id, "retire")}
                      className="flex w-full items-center justify-center gap-1 rounded border border-zinc-700 px-2 py-1 text-[10px] text-zinc-400 hover:border-red-700 hover:text-red-300"
                    >
                      <Skull className="h-3 w-3" /> Retire instance (terminal)
                    </button>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-slate-800 p-8 text-center text-xs text-slate-500">
              {refreshing ? "Loading M8 instances…" : "No M8 instances reported by the runtime."}
            </div>
          )}
        </div>

        <aside className="space-y-4 2xl:col-span-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <PiggyBank className="h-4 w-4 text-emerald-400" /> USD Vault
              </div>
              <span className="font-mono text-lg font-bold text-emerald-400">${Number(vault?.balance_usd ?? 0).toFixed(2)}</span>
            </div>
            <div className="text-[10px] text-slate-500">
              {vault?.entries_count ?? 0} profit sweeps · last: {vault?.last_sweep?.strategy_id?.split("__")[0] ?? "—"}
            </div>
            {zoneDist && <div className="mt-3 flex flex-wrap gap-1.5">
              {Object.entries(zoneDist).map(([zone, count]) => (
                <span key={zone} className="rounded border border-slate-700 px-2 py-1 text-[10px] text-slate-300">{zone}: {count}</span>
              ))}
            </div>}
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
            <div className="mb-2 flex items-center gap-2 px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
              <Activity className="h-4 w-4 text-cyan-400" /> MFE / MAE Autopsy Scatter
            </div>
            <MfeMaeScatter events={autopsies} />
          </div>
        </aside>
      </div>
    </section>
  );
}
