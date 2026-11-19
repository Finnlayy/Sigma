/**
 * =========================================================
 * Datei:      src/components/SigmaTerminal.tsx
 * Zweck:      §3.2 / §8 — Sigma Terminal: shadcn Resizable+Tabs Dock
 *             mit Panel-Registry und Presets. Layout in localStorage.
 * System:     Manas: Ciel Core Matrix — Projekt:Sigma
 * =========================================================
 */
import { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronLeft,
  LayoutGrid,
  LineChart,
  Plus,
  RotateCcw,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { PANEL_REGISTRY, PANEL_TITLES } from "./sigma/panels";
import FocusedWorkspace, {
  KillSwitchAlert,
  WorkspaceStatus,
  sectionForPanel,
} from "./sigma/WorkspaceShell";
import {
  SigmaDock,
  addPanelToActive,
  collectPanels,
  fromFlexLayout,
  type DockNode,
} from "./sigma/dock";
import { sigmaApi, type HealthResponse } from "../lib/sigmaApi";
import {
  SIGMA_FOCUS_PANEL_EVENT,
  type SigmaFocusPanelDetail,
} from "./sigma/OperatorConfirmModal";

const STORAGE_KEY = "sigma.terminal.layout.v2";
const PRESET_KEY = "sigma.terminal.preset.v1";
const MODE_KEY = "sigma.terminal.mode.v1";

export const PRESETS = [
  "BOT_COCKPIT",
  "PINE_IDE",
  "RISK_RADAR",
  "SENTINEL_OPS",
  "CAPITAL_OPS",
  "PAPER_LAB",
  "OBSERVABILITY",
  "ML_INSPECTOR",
  "OVERVIEW",
  "LIBRARY",
  "QUANT",
  "CONFIG",
  "QUANTUM_OPS",
  "POSITION_DESK",
  "RESEARCH_LAB",
] as const;
export type Preset = (typeof PRESETS)[number];

const tab = (component: string) => ({ type: "tab" as const, component });
const row = (weight: number, children: unknown[]) => ({
  type: "row",
  weight,
  children,
});
const set = (weight: number, components: string[]) => ({
  type: "tabset",
  weight,
  children: components.map(tab),
});

const PRESET_LAYOUTS: Record<
  Preset,
  { type: string; weight?: number; children?: unknown[] }
> = {
  BOT_COCKPIT: {
    type: "row",
    children: [
      row(70, [set(60, ["MarketChart"]), set(40, ["VirtualBotDeck"])]),
      row(30, [
        set(50, ["RewardXPMatrixPanel", "MarketRadarPanel"]),
        set(50, ["AcademyBadgeMatrix", "TelegramOperatorPanel"]),
      ]),
    ],
  },
  PINE_IDE: {
    type: "row",
    children: [
      set(55, ["PineStudio"]),
      row(45, [
        set(60, ["MarketChart"]),
        set(40, ["TvJobsPanel", "AcademyBadgeMatrix"]),
      ]),
    ],
  },
  RISK_RADAR: {
    type: "row",
    children: [
      row(60, [set(45, ["RiskGauges"]), set(55, ["MarketChart"])]),
      row(40, [
        set(34, ["DeadmanSwitchPanel", "MarketRadarPanel"]),
        set(33, ["MemoryWatchdogPanel"]),
        set(33, ["SelfOptimizingMLPanel"]),
      ]),
    ],
  },
  SENTINEL_OPS: {
    type: "row",
    children: [
      row(55, [
        set(34, ["DeadmanSwitchPanel"]),
        set(33, ["MemoryWatchdogPanel"]),
        set(33, ["RiskGauges"]),
      ]),
      row(45, [
        set(50, ["TelegramOperatorPanel", "LLMConsole"]),
        set(50, ["TvJobsPanel", "SelfOptimizingMLPanel"]),
      ]),
    ],
  },
  CAPITAL_OPS: {
    type: "row",
    children: [
      row(55, [
        set(34, ["FlywheelBudgetPanel"]),
        set(33, ["OrderReceiptsPanel"]),
        set(33, ["ContagionRadarPanel"]),
      ]),
      row(45, [
        set(34, ["OrderbookConfluencePanel"]),
        set(33, ["SchedulerTelemetryPanel"]),
        set(33, ["RateLimiterPanel"]),
      ]),
    ],
  },
  ML_INSPECTOR: {
    type: "row",
    children: [
      set(60, ["NetronVisualizerPanel"]),
      set(40, ["SelfOptimizingMLPanel", "AcademyBadgeMatrix"]),
    ],
  },
  OBSERVABILITY: {
    type: "row",
    children: [
      set(60, ["ProcessLogView"]),
      row(40, [
        set(50, ["DiagnosticsErrorPanel"]),
        set(50, ["SchedulerTelemetryPanel"]),
      ]),
    ],
  },
  PAPER_LAB: {
    type: "row",
    children: [
      row(60, [set(50, ["PaperLabPanel"]), set(50, ["MarketChart"])]),
      row(40, [
        set(50, ["VirtualBotDeck"]),
        set(50, ["AcademyBadgeMatrix", "OrderReceiptsPanel"]),
      ]),
    ],
  },
  OVERVIEW: {
    type: "row",
    children: [
      row(65, [set(60, ["OverviewMetricsPanel"]), set(40, ["MarketChart"])]),
      row(35, [set(50, ["QueueMatrixPanel"]), set(50, ["LedgersPanel"])]),
    ],
  },
  LIBRARY: {
    type: "row",
    children: [
      set(55, ["StrategyLibraryPanel"]),
      row(45, [
        set(55, ["PineStudio"]),
        set(45, ["BacktestPanel", "GeneticPanel"]),
      ]),
    ],
  },
  QUANT: {
    type: "row",
    children: [
      set(40, ["SystemHealthPanel"]),
      row(60, [
        set(50, ["RegimePanel"]),
        set(50, ["ExecutionRiskPanel", "AcademyRegistryPanel"]),
      ]),
    ],
  },
  CONFIG: {
    type: "row",
    children: [
      set(55, ["SettingsPanel", "DesktopServicesPanel"]),
      row(45, [set(50, ["DeadmanSwitchPanel"]), set(50, ["RiskGauges"])]),
    ],
  },
  // MP-17 — Sigma-Forschungs-Presets (UI-Spezifikation §4)
  QUANTUM_OPS: {
    type: "row",
    children: [
      set(60, ["QuantumRegimePanel_"]),
      row(40, [
        set(50, ["PowerPhysicsPanel_"]),
        set(50, ["SymbolScoutPanel_"]),
      ]),
      row(60, [
        set(50, ["MarketChart", "MarketGeometryPanel_"]),
        set(50, ["PolymarketPanel_", "OnnxBrainPanel_"]),
      ]),
    ],
  },
  POSITION_DESK: {
    type: "row",
    children: [
      set(50, ["LadderArchitectPanel_", "FractalTradePanel_"]),
      row(50, [
        set(60, ["MarketChart"]),
        set(40, ["RiskGuardPanel_", "UnwindPanel_", "ProvisionerPanel_"]),
      ]),
    ],
  },
  RESEARCH_LAB: {
    type: "row",
    children: [
      set(55, ["ResearchLabPanel_"]),
      row(45, [
        set(50, ["PowerPhysicsPanel_", "BacktestPanel"]),
        set(50, ["GeneticPanel", "MarketChart"]),
      ]),
    ],
  },
};

function buildTree(preset: Preset): DockNode {
  return fromFlexLayout(
    PRESET_LAYOUTS[preset] as Parameters<typeof fromFlexLayout>[0],
  );
}

function loadTree(preset: Preset): DockNode {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored) {
      const parsed = JSON.parse(stored) as { preset?: string; tree?: DockNode };
      if (parsed.preset === preset && parsed.tree) return parsed.tree;
    }
  } catch {
    /* ignore */
  }
  return buildTree(preset);
}

export default function SigmaTerminal() {
  const [preset, setPreset] = useState<Preset>(
    () => (localStorage.getItem(PRESET_KEY) as Preset) || "BOT_COCKPIT",
  );
  const [tree, setTree] = useState<DockNode>(() =>
    loadTree((localStorage.getItem(PRESET_KEY) as Preset) || "BOT_COCKPIT"),
  );
  const [mode, setMode] = useState<"focused" | "advanced">(() =>
    localStorage.getItem(MODE_KEY) === "advanced" ? "advanced" : "focused",
  );
  const [activePanel, setActivePanel] = useState("MarketChart");
  const [activeTabset, setActiveTabset] = useState("");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [latencyMs, setLatencyMs] = useState<number | null>(null);

  useEffect(() => {
    const load = () => {
      void sigmaApi.health().then(setHealth);
      void fetch("/api/kraken/status")
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (d?.latencyMs != null) setLatencyMs(d.latencyMs);
        })
        .catch(() => undefined);
    };
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  // Scout "Provisionieren" opens the requested tool in the focused shell.
  useEffect(() => {
    const onFocus = (ev: Event) => {
      const detail = (ev as CustomEvent<SigmaFocusPanelDetail>).detail;
      if (!detail?.panelId || !(detail.panelId in PANEL_REGISTRY)) return;
      setActivePanel(detail.panelId);
      setMode("focused");
      localStorage.setItem(MODE_KEY, "focused");
    };
    window.addEventListener(SIGMA_FOCUS_PANEL_EVENT, onFocus);
    return () => window.removeEventListener(SIGMA_FOCUS_PANEL_EVENT, onFocus);
  }, []);

  const persist = useCallback(
    (next: DockNode, p = preset) => {
      setTree(next);
      try {
        localStorage.setItem(
          STORAGE_KEY,
          JSON.stringify({ preset: p, tree: next }),
        );
      } catch {
        /* quota */
      }
    },
    [preset],
  );

  const applyPreset = (p: Preset) => {
    setPreset(p);
    localStorage.setItem(PRESET_KEY, p);
    localStorage.removeItem(STORAGE_KEY);
    persist(buildTree(p), p);
  };

  const openAdvanced = () => {
    setMode("advanced");
    localStorage.setItem(MODE_KEY, "advanced");
  };

  const openFocused = () => {
    setMode("focused");
    localStorage.setItem(MODE_KEY, "focused");
  };

  const online = !!health;
  const killed = !!health?.kill_switch;

  if (mode === "focused") {
    return (
      <FocusedWorkspace
        activePanel={activePanel}
        onSelectPanel={setActivePanel}
        health={health}
        latencyMs={latencyMs}
        killed={killed}
        onOpenAdvanced={openAdvanced}
      />
    );
  }

  const open = collectPanels(tree);
  const missing = Object.keys(PANEL_REGISTRY).filter((key) => !open.has(key));
  const activeSection = sectionForPanel(activePanel);

  return (
    <div className="sigma-workspace flex h-full min-h-0 flex-col bg-[#08080a] text-[#f4f4f4]">
      <header className="workspace-topbar">
        <button
          type="button"
          className="workspace-brand"
          onClick={openFocused}
          aria-label="Return to focused workspace"
        >
          <span className="workspace-brand__mark" aria-hidden="true">
            <LineChart size={15} strokeWidth={2.2} />
          </span>
          <span className="workspace-brand__name">SIGMA</span>
          <span className="workspace-brand__descriptor">Trading workspace</span>
        </button>
        <div className="workspace-advanced-title">
          <LayoutGrid size={13} />
          Advanced layouts
        </div>
        <div className="workspace-topbar__actions">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="outline"
                size="sm"
                className="h-7 gap-2 border-[#34353b] bg-[#101013] px-2.5 text-[11px] text-zinc-300"
              >
                {preset.replace(/_/g, " ")}
                <ChevronDown className="size-3" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="max-h-96 w-64 overflow-y-auto border-[#34353b] bg-[#131317]"
            >
              <DropdownMenuLabel className="text-[10px] uppercase tracking-wider text-zinc-500">
                Docking presets
              </DropdownMenuLabel>
              {PRESETS.map((p) => (
                <DropdownMenuItem
                  key={p}
                  onClick={() => applyPreset(p)}
                  className="justify-between text-xs"
                >
                  {p.replace(/_/g, " ")}
                  {p === preset && <Check className="size-3 text-sky-400" />}
                </DropdownMenuItem>
              ))}
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={openFocused} className="text-xs">
                <ChevronLeft /> Return to focused workspace
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[11px] text-zinc-400"
            onClick={openFocused}
          >
            <ChevronLeft size={13} /> Done
          </Button>
        </div>
      </header>

      {killed && <KillSwitchAlert />}

      <div className="workspace-toolbar">
        <div className="workspace-toolbar__location">
          <span>Custom workspace</span>
          <span className="text-zinc-600">/</span>
          <strong>{preset.replace(/_/g, " ")}</strong>
        </div>
        <div className="workspace-toolbar__actions">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 gap-1.5 px-2 text-[11px] text-zinc-400"
            title="Reset this layout"
            onClick={() => applyPreset(preset)}
          >
            <RotateCcw size={12} /> Reset layout
          </Button>
          {missing.length > 0 && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 gap-1.5 px-2 text-[11px] text-zinc-400"
                >
                  <Plus size={12} /> Add panel
                  <ChevronDown className="size-3" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="end"
                className="max-h-80 w-60 overflow-y-auto border-[#34353b] bg-[#131317]"
              >
                <DropdownMenuLabel className="text-[10px] uppercase tracking-wider text-zinc-500">
                  Add to active tab group
                </DropdownMenuLabel>
                {missing.map((panel) => (
                  <DropdownMenuItem
                    key={panel}
                    onClick={() => {
                      const target = activeTabset || collectFirstTabset(tree);
                      persist(addPanelToActive(tree, target, panel));
                    }}
                    className="text-xs"
                  >
                    {PANEL_TITLES[panel] ?? panel}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
      </div>

      <main className="relative min-h-0 flex-1" aria-label="Advanced docking workspace">
        <SigmaDock
          tree={tree}
          onChange={persist}
          activeTabsetId={activeTabset}
          onActiveTabset={setActiveTabset}
        />
      </main>

      <footer className="workspace-statusbar">
        <WorkspaceStatus health={health} latencyMs={latencyMs} compact />
        <span className="workspace-statusbar__hint">
          {online ? "Connected" : "Core offline"} · {activeSection.label} tool selected in focused view
        </span>
      </footer>
    </div>
  );
}

function collectFirstTabset(node: DockNode): string {
  if (node.type === "tabset") return node.id;
  return collectFirstTabset(node.children[0]);
}
