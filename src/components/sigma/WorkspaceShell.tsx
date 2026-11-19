import { useEffect, useMemo, useState, type ComponentType } from "react";
import {
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Columns2,
  FlaskConical,
  LayoutGrid,
  LineChart,
  PanelRightClose,
  Settings2,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  WifiOff,
  X,
  type LucideIcon,
} from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import type { HealthResponse } from "../../lib/sigmaApi";
import { PANEL_REGISTRY, PANEL_TITLES } from "./panels";

export type WorkspaceSectionId =
  | "market"
  | "strategies"
  | "research"
  | "risk"
  | "system";

type WorkspaceSection = {
  id: WorkspaceSectionId;
  label: string;
  icon: LucideIcon;
  companion: string;
  panels: string[];
};

/**
 * Task-oriented navigation over the existing panel registry. The registry
 * remains the source of truth for rendering; this file only organises it.
 */
export const WORKSPACE_SECTIONS: WorkspaceSection[] = [
  {
    id: "market",
    label: "Market",
    icon: LineChart,
    companion: "VirtualBotDeck",
    panels: [
      "MarketChart",
      "MarketDataSourcesPanel",
      "VirtualBotDeck",
      "MarketRadarPanel",
      "PaperLabPanel",
      "QueueMatrixPanel",
      "LedgersPanel",
    ],
  },
  {
    id: "strategies",
    label: "Strategies",
    icon: BookOpen,
    companion: "PineStudio",
    panels: [
      "StrategyLibraryPanel",
      "PineStudio",
      "AcademyBadgeMatrix",
      "AcademyRegistryPanel",
      "RewardXPMatrixPanel",
      "SymbolScoutPanel_",
      "LadderArchitectPanel_",
      "FractalTradePanel_",
      "ProvisionerPanel_",
    ],
  },
  {
    id: "research",
    label: "Research",
    icon: FlaskConical,
    companion: "ResearchLabPanel_",
    panels: [
      "BacktestPanel",
      "GeneticPanel",
      "ResearchLabPanel_",
      "DataLakePanel",
      "QuantumRegimePanel_",
      "MarketGeometryPanel_",
      "PowerPhysicsPanel_",
      "PolymarketPanel_",
      "OnnxBrainPanel_",
      "SelfOptimizingMLPanel",
      "NetronVisualizerPanel",
      "RegimePanel",
    ],
  },
  {
    id: "risk",
    label: "Risk",
    icon: ShieldCheck,
    companion: "RiskGuardPanel_",
    panels: [
      "RiskGauges",
      "RiskGuardPanel_",
      "ExecutionRiskPanel",
      "UnwindPanel_",
      "DeadmanSwitchPanel",
      "OrderbookConfluencePanel",
      "ContagionRadarPanel",
      "FlywheelBudgetPanel",
    ],
  },
  {
    id: "system",
    label: "System",
    icon: Settings2,
    companion: "SystemHealthPanel",
    panels: [
      "OverviewMetricsPanel",
      "SystemHealthPanel",
      "ProcessLogView",
      "SettingsPanel",
      "DesktopServicesPanel",
      "DiagnosticsErrorPanel",
      "SchedulerTelemetryPanel",
      "MemoryWatchdogPanel",
      "TvJobsPanel",
      "OrderReceiptsPanel",
      "RateLimiterPanel",
      "TelegramOperatorPanel",
      "LLMConsole",
    ],
  },
];

export function sectionForPanel(panelId: string): WorkspaceSection {
  return (
    WORKSPACE_SECTIONS.find((section) => section.panels.includes(panelId)) ??
    WORKSPACE_SECTIONS[0]
  );
}

function ServiceDot({ ok }: { ok: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-block size-1.5 rounded-full",
        ok ? "bg-emerald-500" : "bg-zinc-600",
      )}
    />
  );
}

export function WorkspaceStatus({
  health,
  latencyMs,
  compact = false,
}: {
  health: HealthResponse | null;
  latencyMs: number | null;
  compact?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex min-w-0 items-center gap-3 font-mono text-[10px] text-zinc-500",
        compact && "gap-2",
      )}
    >
      <span
        className={cn(
          "flex items-center gap-1.5",
          health ? "text-zinc-300" : "text-red-400",
        )}
        title={health ? "Sigma core is reachable" : "Sigma core is offline"}
      >
        {health ? <Wifi size={11} /> : <WifiOff size={11} />}
        Core
      </span>
      <span className="flex items-center gap-1.5" title="Market scraper">
        <ServiceDot ok={!!health?.scraper_ok} /> Scraper
      </span>
      <span className="flex items-center gap-1.5" title="TradingView worker">
        <ServiceDot ok={!!health?.tv_worker_ok} /> TV worker
      </span>
      <span className="hidden tabular-nums sm:inline">
        {latencyMs != null ? `${latencyMs} ms` : "— ms"}
      </span>
      <span className="ml-auto hidden whitespace-nowrap md:inline">
        L{health?.blueprint?.autonomy_level ?? 4} · v
        {health?.blueprint?.blueprint_version ?? "1.2.0"}
      </span>
    </div>
  );
}

export function KillSwitchAlert() {
  return (
    <Alert
      variant="destructive"
      className="rounded-none border-x-0 border-t-0 bg-red-950/40 py-2"
    >
      <ShieldAlert />
      <AlertTitle>Kill switch engaged</AlertTitle>
      <AlertDescription>
        Loop A rejects every webhook (403 BLOCKED) until released.
      </AlertDescription>
    </Alert>
  );
}

function PanelMenu({
  panels,
  activePanel,
  onSelect,
  label,
}: {
  panels: string[];
  activePanel?: string;
  onSelect: (panel: string) => void;
  label: string;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          className="h-7 gap-1.5 px-2 text-[11px] text-zinc-400"
        >
          {label}
          <ChevronDown className="size-3" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="max-h-80 w-60 overflow-y-auto border-[#34353b] bg-[#131317]"
      >
        <DropdownMenuLabel className="text-[10px] uppercase tracking-wider text-zinc-500">
          {label}
        </DropdownMenuLabel>
        {panels.map((panel) => (
          <DropdownMenuItem
            key={panel}
            onClick={() => onSelect(panel)}
            className="justify-between text-xs"
          >
            {PANEL_TITLES[panel] ?? panel}
            {activePanel === panel && <Check className="size-3 text-sky-400" />}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export default function FocusedWorkspace({
  activePanel,
  onSelectPanel,
  health,
  latencyMs,
  killed,
  onOpenAdvanced,
}: {
  activePanel: string;
  onSelectPanel: (panel: string) => void;
  health: HealthResponse | null;
  latencyMs: number | null;
  killed: boolean;
  onOpenAdvanced: () => void;
}) {
  const section = sectionForPanel(activePanel);
  const [companion, setCompanion] = useState<string | null>(null);
  const ActivePanel = PANEL_REGISTRY[activePanel] as ComponentType | undefined;
  const CompanionPanel = companion
    ? (PANEL_REGISTRY[companion] as ComponentType | undefined)
    : undefined;
  const quickPanels = section.panels.slice(0, 5);
  const companionPanels = useMemo(
    () => [...new Set([section.companion, ...section.panels])],
    [section],
  );

  const selectSection = (next: WorkspaceSection) => {
    onSelectPanel(next.panels[0]);
    setCompanion(null);
  };

  const selectPrimary = (panel: string) => {
    onSelectPanel(panel);
    if (companion === panel) setCompanion(null);
  };

  useEffect(() => {
    if (!companion) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCompanion(null);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [companion]);

  return (
    <div className="sigma-workspace flex h-full min-h-0 flex-col bg-[#08080a] text-[#f4f4f4]">
      <header className="workspace-topbar">
        <button
          type="button"
          className="workspace-brand"
          onClick={() => selectSection(WORKSPACE_SECTIONS[0])}
          aria-label="Sigma market workspace"
        >
          <span className="workspace-brand__mark" aria-hidden="true">
            <LineChart size={15} strokeWidth={2.2} />
          </span>
          <span className="workspace-brand__name">SIGMA</span>
          <span className="workspace-brand__descriptor">Trading workspace</span>
        </button>

        <nav className="workspace-nav" aria-label="Workspace sections">
          {WORKSPACE_SECTIONS.map((item) => {
            const Icon = item.icon;
            const active = item.id === section.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? "page" : undefined}
                className={cn("workspace-nav__item", active && "is-active")}
                onClick={() => selectSection(item)}
              >
                <Icon size={13} />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div className="workspace-topbar__actions">
          <span
            className={cn(
              "workspace-mode",
              health?.live_trading && "workspace-mode--live",
            )}
          >
            {health?.live_trading ? "LIVE" : "PAPER"}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 gap-1.5 px-2 text-[11px] text-zinc-400"
            onClick={onOpenAdvanced}
            title="Open advanced docking layouts"
          >
            <LayoutGrid size={13} />
            <span className="hidden lg:inline">Layouts</span>
          </Button>
        </div>
      </header>

      {killed && <KillSwitchAlert />}

      <div className="workspace-toolbar">
        <div className="workspace-toolbar__location">
          <span>{section.label}</span>
          <ChevronRight size={11} className="text-zinc-600" />
          <strong>{PANEL_TITLES[activePanel] ?? activePanel}</strong>
        </div>
        <div className="workspace-toolbar__tabs" role="tablist" aria-label={`${section.label} tools`}>
          {quickPanels.map((panel) => (
            <button
              key={panel}
              type="button"
              role="tab"
              aria-selected={activePanel === panel}
              className={cn(
                "workspace-tool-tab",
                activePanel === panel && "is-active",
              )}
              onClick={() => selectPrimary(panel)}
            >
              {PANEL_TITLES[panel] ?? panel}
            </button>
          ))}
        </div>
        <div className="workspace-toolbar__actions">
          <PanelMenu
            panels={section.panels}
            activePanel={activePanel}
            onSelect={selectPrimary}
            label="All tools"
          />
          <span className="workspace-toolbar__divider" aria-hidden="true" />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="sm"
                className={cn(
                  "h-7 gap-1.5 px-2 text-[11px]",
                  companion ? "text-sky-400" : "text-zinc-400",
                )}
                title="Open a companion panel beside this view"
              >
                <Columns2 size={13} />
                <span className="hidden sm:inline">Side panel</span>
                <ChevronDown className="size-3" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="max-h-80 w-60 overflow-y-auto border-[#34353b] bg-[#131317]"
            >
              <DropdownMenuLabel className="text-[10px] uppercase tracking-wider text-zinc-500">
                Open beside {PANEL_TITLES[activePanel] ?? activePanel}
              </DropdownMenuLabel>
              {companion && (
                <>
                  <DropdownMenuItem
                    onClick={() => setCompanion(null)}
                    className="text-xs text-zinc-400"
                  >
                    <PanelRightClose /> Close side panel
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                </>
              )}
              {companionPanels.map((panel) => (
                <DropdownMenuItem
                  key={panel}
                  disabled={panel === activePanel}
                  onClick={() => setCompanion(panel)}
                  className="justify-between text-xs"
                >
                  {PANEL_TITLES[panel] ?? panel}
                  {companion === panel && <Check className="size-3 text-sky-400" />}
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>

      <main
        className={cn("workspace-main", companion && "has-companion")}
        aria-label={`${section.label} workspace`}
      >
        <section className="workspace-primary" aria-label={PANEL_TITLES[activePanel] ?? activePanel}>
          {ActivePanel ? (
            <ActivePanel />
          ) : (
            <div className="grid h-full place-items-center text-xs text-zinc-500">
              This panel is not registered: {activePanel}
            </div>
          )}
        </section>
        {companion && (
          <aside className="workspace-companion" aria-label="Companion panel">
            <div className="workspace-companion__header">
              <div className="min-w-0">
                <span>Side panel</span>
                <strong>{PANEL_TITLES[companion] ?? companion}</strong>
              </div>
              <Button
                variant="ghost"
                size="icon-xs"
                className="text-zinc-500 hover:text-zinc-100"
                onClick={() => setCompanion(null)}
                aria-label="Close side panel"
                title="Close side panel"
              >
                <X className="size-3.5" />
              </Button>
            </div>
            <div className="min-h-0 flex-1">
              {CompanionPanel ? <CompanionPanel /> : null}
            </div>
          </aside>
        )}
      </main>

      <footer className="workspace-statusbar">
        <WorkspaceStatus health={health} latencyMs={latencyMs} />
        <span className="workspace-statusbar__hint">
          Focused workspace · advanced layouts under Layouts
        </span>
      </footer>
    </div>
  );
}
