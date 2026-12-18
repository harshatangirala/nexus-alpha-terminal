import { useEffect, useMemo, useState, type FunctionComponent } from "react";
import type { IDockviewPanelProps } from "dockview-react";
import { useTerminal, type PageId } from "./store";
import { AlertsPanel } from "./widgets/Alerts";
import { AuctionPanel } from "./widgets/Auction";
import { ChartPanel } from "./widgets/Chart";
import { DepthPanel } from "./widgets/Depth";
import { OpportunitiesPanel, StrategiesMini, StrategiesPanel } from "./widgets/Desk";
import { EconomyMini, EconomyPanel } from "./widgets/Economy";
import { HeatmapPanel, MacroPanel, MoversPanel, NewsPanel } from "./widgets/Feeds";
import { HealthPanel } from "./widgets/Health";
import { AnalystPanel, PaperPanel, SignalsPanel } from "./widgets/Intel";
import { LabPanel, ModelsPanel, VolPanel } from "./widgets/Lab";
import { LiveAlertsMini, LiveAlertsPanel } from "./widgets/LiveFeed";
import { CalendarPanel, CurvePanel, MacroLabPanel } from "./widgets/Macro";
import { FlowsPanel, FuturesPanel, MarketOverviewPanel, ReplayPanel } from "./widgets/Markets";
import { OptionsPanel } from "./widgets/Options";
import { OptionsAnalyticsPanel } from "./widgets/OptionsAnalytics";
import { CompanyPanel, TechnicalsPanel } from "./widgets/Research";
import { ScreenerPanel } from "./widgets/Screener";
import { WatchlistPanel } from "./widgets/Watchlist";
import { BacktestPanel, PortfolioPanel, QuantPanel, RiskPanel } from "./widgets/Workbench";

export type PanelId = "chart" | "watchlist" | "news" | "heatmap" | "macro" | "movers" | "alerts" | "health"
  | "options" | "optionsAnalytics" | "depth" | "technicals" | "company" | "screener" | "auction"
  | "macroLab" | "calendar" | "curve" | "marketIN" | "marketUS" | "marketGL" | "futures" | "flows" | "replay"
  | "portfolio" | "risk" | "quant" | "backtest" | "paper" | "signals" | "analyst"
  | "strategies" | "strategiesMini" | "liveAlerts" | "liveAlertsMini" | "economy" | "economyMini" | "lab" | "models"
  | "vol" | "opportunities";

type C = FunctionComponent<IDockviewPanelProps>;
interface PanelSpec { title: string; component: C; params?: Record<string, unknown>; page: PageId; tab?: string; tile?: boolean }

// Every panel has one home page (where a command or a link takes you). ``tile`` panels can also sit on the home desk.
export const PANELS: Record<PanelId, PanelSpec> = {
  chart: { title: "Chart", component: ChartPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  watchlist: { title: "Watchlist", component: WatchlistPanel, params: { group: "A" }, page: "home", tile: true },
  news: { title: "News", component: NewsPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  heatmap: { title: "Sector heatmap", component: HeatmapPanel, page: "equities", tab: "market", tile: true },
  macro: { title: "Global macro", component: MacroPanel, page: "economy", tab: "macro", tile: true },
  movers: { title: "Top movers", component: MoversPanel, params: { group: "A" }, page: "equities", tab: "market", tile: true },
  alerts: { title: "Price alerts", component: AlertsPanel, params: { group: "A" }, page: "alerts", tile: true },
  health: { title: "Data status", component: HealthPanel, page: "data" },
  options: { title: "Option chain", component: OptionsPanel, page: "options", tile: true },
  optionsAnalytics: { title: "Options analytics", component: OptionsAnalyticsPanel, page: "options", tile: true },
  depth: { title: "Market depth", component: DepthPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  technicals: { title: "Technicals", component: TechnicalsPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  company: { title: "Company", component: CompanyPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  screener: { title: "Screener", component: ScreenerPanel, page: "strategies", tab: "screener", tile: true },
  auction: { title: "Closing auction", component: AuctionPanel, params: { group: "A" }, page: "equities", tab: "stock", tile: true },
  macroLab: { title: "Macro lab", component: MacroLabPanel, page: "economy", tab: "macro" },
  calendar: { title: "Economic calendar", component: CalendarPanel, page: "economy", tab: "calendar", tile: true },
  curve: { title: "Bond yields", component: CurvePanel, page: "economy", tab: "rates" },
  marketIN: { title: "India market", component: MarketOverviewPanel, params: { market: "IN" }, page: "equities", tab: "market", tile: true },
  marketUS: { title: "US market (global input)", component: MarketOverviewPanel, params: { market: "US" }, page: "economy", tab: "markets" },
  marketGL: { title: "Global assets", component: MarketOverviewPanel, params: { market: "GL" }, page: "economy", tab: "markets", tile: true },
  futures: { title: "Futures board", component: FuturesPanel, page: "futures", tile: true },
  flows: { title: "FII / DII holdings", component: FlowsPanel, page: "equities", tab: "market" },
  replay: { title: "Tick replay", component: ReplayPanel, params: { group: "A" }, page: "lab", tab: "tools" },
  portfolio: { title: "Portfolio", component: PortfolioPanel, page: "portfolio" },
  risk: { title: "Risk", component: RiskPanel, page: "portfolio", tile: true },
  quant: { title: "Quant lab", component: QuantPanel, page: "lab", tab: "quant" },
  backtest: { title: "Backtest", component: BacktestPanel, page: "lab", tab: "backtest" },
  paper: { title: "Manual paper trading", component: PaperPanel, page: "portfolio", tile: true },
  signals: { title: "Signal rules", component: SignalsPanel, page: "alerts" },
  analyst: { title: "AI analyst", component: AnalystPanel, page: "lab", tab: "analyst" },
  strategies: { title: "Strategy desk", component: StrategiesPanel as unknown as C, page: "strategies", tab: "desk" },
  strategiesMini: { title: "Strategy P&L", component: StrategiesMini as unknown as C, page: "strategies", tab: "desk", tile: true },
  liveAlerts: { title: "Live alerts", component: LiveAlertsPanel as unknown as C, page: "alerts" },
  liveAlertsMini: { title: "Live alerts", component: LiveAlertsMini as unknown as C, page: "alerts", tile: true },
  economy: { title: "Economy", component: EconomyPanel as unknown as C, page: "economy", tab: "insights" },
  economyMini: { title: "Macro backdrop", component: EconomyMini as unknown as C, page: "economy", tab: "insights", tile: true },
  lab: { title: "Live evaluation", component: LabPanel as unknown as C, page: "lab", tab: "live" },
  models: { title: "Model registry", component: ModelsPanel as unknown as C, page: "lab", tab: "models" },
  vol: { title: "Volatility cockpit", component: VolPanel as unknown as C, page: "options", tile: true },
  opportunities: { title: "Set-ups near trigger", component: OpportunitiesPanel as unknown as C, page: "strategies", tab: "setups", tile: true },
};

export const TILE_TYPES = (Object.keys(PANELS) as PanelId[]).filter((k) => PANELS[k].tile);

/** Renders a widget outside a dock: its parameters live in React state and ``updateParameters`` works as before. */
export function Embedded({ id, params }: { id: PanelId; params?: Record<string, unknown> }) {
  const spec = PANELS[id];
  const seed = JSON.stringify(params ?? {});
  const [p, setP] = useState<Record<string, unknown>>(() => ({ ...(spec.params ?? {}), ...(params ?? {}) }));
  useEffect(() => {
    if (params) setP((cur) => ({ ...cur, ...params }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [seed]);
  const props = useMemo(() => ({
    params: p,
    api: { updateParameters: (next: Record<string, unknown>) => setP(next), setTitle: () => undefined, id },
    containerApi: {},
  }) as unknown as IDockviewPanelProps, [p, id]);
  const Comp = spec.component;
  return <Comp {...props} />;
}

/** Go to the page that owns a panel (home-desk panels are added as a tile if there is room). */
export function focusPanel(id: PanelId): void {
  const s = useTerminal.getState();
  const spec = PANELS[id];
  if (spec.page === "home") {
    if (!s.tiles.some((t) => t.type === id)) s.addTile(id);
    s.setPage("home");
    return;
  }
  s.setPage(spec.page, spec.tab);
}

export function focusPanels(ids: PanelId[]): void {
  ids.forEach(focusPanel);
}

/** A click on any instrument: select it and show its chart (the home desk chart if one is open, else the Equities page). */
export function openChart(key: string, group: "A" | "B" = "A"): void {
  const s = useTerminal.getState();
  s.select(group, key);
  if (group !== "A") return;
  if (s.page === "home" && s.tiles.some((t) => t.type === "chart" && !t.collapsed)) return;
  s.setPage("equities", "stock");
}

export function resetLayout(): void {
  const s = useTerminal.getState();
  s.resetTiles();
  s.setPage("home");
}
